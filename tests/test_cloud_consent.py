"""Tests for Smart Persistent Cloud Consent Management & Hard Security Blocks."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import List

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.models.hybrid_router import HybridRouter, HybridRoutingMode
from core.models.registry import ModelCapability, ModelCapabilityRegistry
from core.security.audit_log import SecurityAuditLog
from core.security.cloud_consent import (
    CloudConsentManager,
    CloudConsentMode,
    CloudConsentRequest,
    CloudConsentResponse,
    classify_sensitive_content,
)


def _make_hybrid_router(consent_mgr: CloudConsentManager, cb) -> HybridRouter:
    reg = ModelCapabilityRegistry()
    reg.register(ModelCapability(name="qwen2.5-coder:7b", provider="ollama", tier="fast", is_local=True))
    reg.register(
        ModelCapability(
            name="meta-llama/llama-3.3-70b-instruct:free",
            provider="openai_compatible",
            tier="heavy",
            is_local=False,
        )
    )
    return HybridRouter(
        registry=reg,
        mode=HybridRoutingMode.CLOUD_FIRST,
        cloud_consent_cb=cb,
        consent_manager=consent_mgr,
    )


@pytest.mark.unit
def test_session_consent_prevents_repeated_prompts_and_resets_on_restart(tmp_path):
    prefs = tmp_path / "cloud_consent.json"
    mgr = CloudConsentManager(prefs_path=prefs)
    prompts: List[CloudConsentRequest] = []

    def _cb(req: CloudConsentRequest) -> CloudConsentResponse:
        prompts.append(req)
        return CloudConsentResponse("allow_session", remember_categories=req.categories, remember_provider=req.provider)

    cls = classify_sensitive_content([{"role": "user", "content": "Hello"}], contains_local_memory=True)
    ev1 = mgr.evaluate(provider="openai_compatible", model="llama", classification=cls, interactive_cb=_cb)
    ev2 = mgr.evaluate(provider="openai_compatible", model="llama", classification=cls, interactive_cb=_cb)
    assert ev1.allowed is True and ev1.prompted is True
    assert ev2.allowed is True and ev2.prompted is False
    assert len(prompts) == 1

    # Simulated restart: session grant does NOT persist across instances
    mgr_restarted = CloudConsentManager(prefs_path=prefs)
    ev3 = mgr_restarted.evaluate(provider="openai_compatible", model="llama", classification=cls, interactive_cb=None)
    assert ev3.allowed is False


@pytest.mark.unit
def test_persistent_consent_across_restarts_and_revocation(tmp_path):
    prefs = tmp_path / "cloud_consent.json"
    mgr = CloudConsentManager(prefs_path=prefs)
    cls = classify_sensitive_content([{"role": "user", "content": "Hello"}], contains_local_memory=True)

    ev1 = mgr.evaluate(
        provider="openai_compatible",
        model="llama",
        classification=cls,
        interactive_cb=lambda req: CloudConsentResponse(
            "remember", remember_categories=req.categories, remember_provider=req.provider, expiry_days=30
        ),
    )
    assert ev1.allowed is True and ev1.prompted is True

    # Reload from disk (simulated restart)
    mgr2 = CloudConsentManager(prefs_path=prefs)
    ev2 = mgr2.evaluate(provider="openai_compatible", model="llama", classification=cls, interactive_cb=None)
    assert ev2.allowed is True and ev2.prompted is False

    # Revoke all permissions -> must block/re-prompt
    mgr2.revoke_all()
    mgr3 = CloudConsentManager(prefs_path=prefs)
    ev3 = mgr3.evaluate(provider="openai_compatible", model="llama", classification=cls, interactive_cb=None)
    assert ev3.allowed is False


@pytest.mark.unit
def test_consent_expiration_reprompts(tmp_path):
    prefs = tmp_path / "cloud_consent.json"
    mgr = CloudConsentManager(prefs_path=prefs)
    mgr.grant_persistent("openai_compatible", ["local_memory"], expiry_days=7)

    cls = classify_sensitive_content([{"role": "user", "content": "Hello"}], contains_local_memory=True)
    future = time.time() + (8 * 86400)
    ev = mgr.evaluate(provider="openai_compatible", model="llama", classification=cls, interactive_cb=None, now=future)
    assert ev.allowed is False


@pytest.mark.unit
def test_provider_and_category_specific_permissions(tmp_path):
    prefs = tmp_path / "cloud_consent.json"
    mgr = CloudConsentManager(prefs_path=prefs)
    mgr.grant_persistent("openai_compatible", ["local_memory"], expiry_days=30)

    cls_mem = classify_sensitive_content([{"role": "user", "content": "Hello"}], contains_local_memory=True)
    assert mgr.evaluate(provider="openai_compatible", model="m", classification=cls_mem).allowed is True
    # Different provider -> NOT covered
    assert mgr.evaluate(provider="other_cloud", model="m", classification=cls_mem).allowed is False

    # New category (workspace_paths) on same provider -> NOT covered without new consent
    cls_path = classify_sensitive_content([{"role": "user", "content": r"Open C:\Users\demo\notes.txt"}], contains_local_memory=True)
    assert "workspace_paths" in cls_path.categories
    assert mgr.evaluate(provider="openai_compatible", model="m", classification=cls_path, interactive_cb=None).allowed is False


@pytest.mark.unit
def test_local_only_and_denied_consent_keep_hybrid_router_local(tmp_path):
    prefs = tmp_path / "cloud_consent.json"
    mgr = CloudConsentManager(prefs_path=prefs)
    prompts = 0

    def _deny_cb(_req):
        nonlocal prompts
        prompts += 1
        return CloudConsentResponse("deny_local")

    router = _make_hybrid_router(mgr, _deny_cb)
    d1 = router.select_route([{"role": "user", "content": "Hi"}], contains_local_memory=True, local_available=True, cloud_available=True)
    assert d1.is_local is True and d1.privacy_blocked_cloud is True and prompts == 1

    mgr.set_mode(CloudConsentMode.LOCAL_ONLY)
    d2 = router.select_route([{"role": "user", "content": "Hi"}], contains_local_memory=False, local_available=True, cloud_available=True)
    # Local-only blocks protected categories; ordinary non-sensitive messages still check local_only when categories exist
    cls_mem = classify_sensitive_content([{"role": "user", "content": "Hi"}], contains_local_memory=True)
    ev = mgr.evaluate(provider="openai_compatible", model="llama", classification=cls_mem, interactive_cb=_deny_cb)
    assert ev.allowed is False and ev.prompted is False


@pytest.mark.security
@pytest.mark.parametrize(
    "secret_text",
    [
        "My password=SuperSecret123",
        "Check .env file contents",
        r"Read C:\Users\me\.ssh\id_rsa",
        r"Open C:\Users\me\.aws\credentials",
        "Key is sk-or-v1-abc123def456ghi789",
    ],
)
def test_hard_blocked_credentials_never_transmitted_even_with_remember(tmp_path, secret_text):
    prefs = tmp_path / "cloud_consent.json"
    audit = SecurityAuditLog(tmp_path / "audit.jsonl")
    mgr = CloudConsentManager(prefs_path=prefs, audit_log=audit)
    mgr.grant_persistent("openai_compatible", ["local_memory", "workspace_paths", "privacy_marked"], expiry_days=30)

    router = _make_hybrid_router(mgr, lambda _req: CloudConsentResponse("allow_once"))
    decision = router.select_route(
        [{"role": "user", "content": secret_text}],
        contains_local_memory=True,
        local_available=True,
        cloud_available=True,
    )
    assert decision.is_local is True
    assert decision.privacy_blocked_cloud is True

    # Audit log must never contain raw secret value
    log_text = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "SuperSecret123" not in log_text
    assert "sk-or-v1-abc123def456ghi789" not in log_text
    assert "hard_blocked" in log_text


@pytest.mark.unit
def test_hybrid_router_no_repeated_prompts_after_session_approval(tmp_path):
    prefs = tmp_path / "cloud_consent.json"
    mgr = CloudConsentManager(prefs_path=prefs)
    prompt_count = 0

    def _cb(req):
        nonlocal prompt_count
        prompt_count += 1
        return CloudConsentResponse("allow_session", remember_categories=req.categories, remember_provider=req.provider)

    router = _make_hybrid_router(mgr, _cb)
    for _ in range(5):
        d = router.select_route([{"role": "user", "content": "Explain async IO"}], contains_local_memory=True, local_available=True, cloud_available=True)
        assert d.is_local is False
    assert prompt_count == 1
