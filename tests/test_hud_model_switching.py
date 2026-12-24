"""Tests for HUD Model Switching, Strict LOCAL/ONLINE/AUTO Routing, Privacy, and Cost Controls."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.models.adapters import ModelAdapter, ModelResponse, TokenUsage
from core.models.hybrid_router import (
    HybridRouter,
    HybridRoutingMode,
    load_model_preferences,
    save_model_preferences,
)
from core.models.orchestrator import ModelOrchestrator
from core.models.registry import ModelCapability, ModelCapabilityRegistry
from llm_brain import OllamaBrain


class _MockAdapter(ModelAdapter):
    def __init__(
        self,
        provider_name: str,
        *,
        healthy: bool = True,
        api_key: Optional[str] = "mock-key",
        reply_prefix: str = "reply",
        fail_with: Optional[Exception] = None,
    ) -> None:
        self.provider_name = provider_name
        self._healthy = healthy
        if api_key is not None:
            self.api_key = api_key
        self._reply_prefix = reply_prefix
        self._fail_with = fail_with
        self.calls: List[Dict[str, Any]] = []

    def health_check(self, timeout_s: float = 3.0) -> bool:
        return self._healthy

    def generate(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> ModelResponse:
        if abort_event and abort_event.is_set():
            raise InterruptedError("Aborted")
        if self._fail_with is not None:
            raise self._fail_with
        self.calls.append({"model": model, "messages": list(messages)})
        return ModelResponse(
            text=f"{self._reply_prefix} via {model}.",
            model=model,
            provider=self.provider_name,
            usage=TokenUsage(prompt_tokens=100, completion_tokens=50),
            latency_ms=12.5,
        )

    def stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> Iterable[str]:
        if self._fail_with is not None:
            raise self._fail_with
        self.calls.append({"model": model, "messages": list(messages), "stream": True})
        for tok in (f"{self._reply_prefix} ", f"from {model}. ", "Done."):
            if abort_event and abort_event.is_set():
                return
            yield tok


def _make_test_brain(
    *,
    local_healthy: bool = True,
    cloud_healthy: bool = True,
    cloud_key: str = "sk-test-123",
    cloud_fail: Optional[Exception] = None,
    local_fail: Optional[Exception] = None,
) -> tuple[OllamaBrain, _MockAdapter, _MockAdapter]:
    reg = ModelCapabilityRegistry()
    reg.register(ModelCapability(name="qwen2.5-coder:7b", provider="ollama", tier="fast", is_local=True, supports_tools=True))
    reg.register(ModelCapability(name="qwen3.8-27b-64k:latest", provider="ollama", tier="heavy", is_local=True, supports_tools=True))
    reg.register(
        ModelCapability(
            name="meta-llama/llama-3.3-70b-instruct:free",
            provider="openai_compatible",
            tier="heavy",
            is_local=False,
            supports_tools=True,
            cost_per_1k_prompt_usd=0.002,
            cost_per_1k_completion_usd=0.006,
        )
    )
    local_ad = _MockAdapter("ollama", healthy=local_healthy, api_key=None, reply_prefix="Local", fail_with=local_fail)
    cloud_ad = _MockAdapter("openai_compatible", healthy=cloud_healthy, api_key=cloud_key, reply_prefix="Cloud", fail_with=cloud_fail)
    orch = ModelOrchestrator(registry=reg, adapters={"ollama": local_ad, "openai_compatible": cloud_ad})
    brain = OllamaBrain(orchestrator=orch)
    return brain, local_ad, cloud_ad


# 1. Local mode with Ollama available (mocked)
@pytest.mark.unit
def test_local_mode_with_ollama_available():
    brain, local_ad, cloud_ad = _make_test_brain(local_healthy=True, cloud_healthy=True)
    brain.set_hud_provider_mode("LOCAL", "qwen2.5-coder:7b", persist=False)
    reply = brain.chat([{"role": "user", "content": "Hello"}], tools=[], use_hybrid=True)
    assert "Local via qwen2.5-coder:7b" in reply.text
    assert brain.last_provider == "ollama"
    assert brain.last_model == "qwen2.5-coder:7b"
    assert len(cloud_ad.calls) == 0


# 1b. Genuine local Ollama availability check (real integration)
@pytest.mark.integration
def test_real_ollama_provider_detection():
    """Real check against local Ollama (skips gracefully if daemon is stopped)."""
    brain = OllamaBrain()
    if not brain.is_ollama_available():
        pytest.skip("Local Ollama service not running")
    models = brain.get_installed_models()
    assert len(models) >= 1


# 2. Local mode with Ollama unavailable -> MUST NOT silently switch to cloud
@pytest.mark.unit
def test_local_mode_ollama_unavailable_no_cloud_fallback():
    brain, _local_ad, cloud_ad = _make_test_brain(
        local_healthy=False,
        cloud_healthy=True,
        local_fail=ConnectionError("Ollama connection refused"),
    )
    brain.set_hud_provider_mode("LOCAL", "qwen2.5-coder:7b", persist=False)
    with pytest.raises(RuntimeError):
        brain.chat([{"role": "user", "content": "Hello"}], tools=[], use_hybrid=True)
    assert len(cloud_ad.calls) == 0


# 3. Online mode with OpenRouter available (mocked)
@pytest.mark.unit
def test_online_mode_with_openrouter_available():
    brain, local_ad, cloud_ad = _make_test_brain(local_healthy=True, cloud_healthy=True)
    brain.set_hud_provider_mode("ONLINE", "meta-llama/llama-3.3-70b-instruct:free", persist=False)
    reply = brain.chat([{"role": "user", "content": "Explain caching"}], tools=[], use_hybrid=True)
    assert "Cloud via meta-llama/llama-3.3-70b-instruct:free" in reply.text
    assert brain.last_provider == "openai_compatible"
    assert len(local_ad.calls) == 0


# 4. Online mode with invalid/missing credentials -> clear error, NO local fallback, NO secret leak
@pytest.mark.security
def test_online_mode_invalid_credentials_no_local_fallback():
    secret = "sk-or-v1-secret-should-not-leak"
    brain, local_ad, _cloud_ad = _make_test_brain(
        local_healthy=True,
        cloud_key="",
        cloud_fail=PermissionError(f"HTTP 401 Unauthorized for key {secret}"),
    )
    brain.set_hud_provider_mode("ONLINE", "meta-llama/llama-3.3-70b-instruct:free", persist=False)
    with pytest.raises(RuntimeError) as exc_info:
        brain.chat([{"role": "user", "content": "Hello"}], tools=[], use_hybrid=True)
    assert len(local_ad.calls) == 0
    assert secret not in str(exc_info.value)
    assert "401" in str(exc_info.value) or "blocked" in str(exc_info.value).lower() or "unavailable" in str(exc_info.value).lower()


# 5. Online mode with network unavailable -> MUST NOT silently switch to local
@pytest.mark.unit
def test_online_mode_network_unavailable_no_local_fallback():
    brain, local_ad, _cloud_ad = _make_test_brain(
        local_healthy=True,
        cloud_healthy=False,
        cloud_fail=TimeoutError("Network unreachable"),
    )
    brain.set_hud_provider_mode("ONLINE", "meta-llama/llama-3.3-70b-instruct:free", persist=False)
    with pytest.raises(RuntimeError):
        brain.chat([{"role": "user", "content": "Hello"}], tools=[], use_hybrid=True)
    assert len(local_ad.calls) == 0


# 6, 7, 8. Auto mode routing
@pytest.mark.unit
def test_auto_mode_routing_both_local_only_and_cloud_only():
    brain, local_ad, cloud_ad = _make_test_brain(local_healthy=True, cloud_healthy=True)
    brain.set_hud_provider_mode("AUTO", persist=False)

    # Heavy non-sensitive -> cloud
    r1 = brain.chat([{"role": "user", "content": "Design distributed consensus"}], tools=[], complexity="heavy", use_hybrid=True)
    assert brain.last_provider == "openai_compatible"
    assert "Cloud" in r1.text

    # Cloud unavailable -> local fallback
    brain2, local_ad2, _ = _make_test_brain(local_healthy=True, cloud_key="")
    brain2.set_hud_provider_mode("AUTO", persist=False)
    brain2.chat([{"role": "user", "content": "Design distributed consensus"}], tools=[], complexity="heavy", use_hybrid=True)
    assert brain2.last_provider == "ollama"
    assert len(local_ad2.calls) == 1

    # Local unavailable -> routes to cloud
    brain3, _, cloud_ad3 = _make_test_brain(local_healthy=False, cloud_healthy=True)
    brain3.set_hud_provider_mode("AUTO", persist=False)
    brain3.chat([{"role": "user", "content": "Summarize"}], tools=[], complexity="fast", use_hybrid=True)
    assert brain3.last_provider == "openai_compatible"
    assert len(cloud_ad3.calls) == 1


# 9. Manual model switching during existing conversation preserves context & preferences
@pytest.mark.unit
def test_manual_switching_preserves_conversation_and_preferences(tmp_path):
    brain, local_ad, cloud_ad = _make_test_brain(local_healthy=True, cloud_healthy=True)
    history = [
        {"role": "user", "content": "My project is called Jarvis 2."},
        {"role": "assistant", "content": "Understood, Jarvis 2."},
        {"role": "user", "content": "Continue architecture notes."},
    ]
    brain.set_hud_provider_mode("LOCAL", "qwen2.5-coder:7b", persist=False)
    brain.chat(history, tools=[], use_hybrid=True)
    assert len(local_ad.calls[-1]["messages"]) == 4  # system + 3 turns

    brain.set_hud_provider_mode("ONLINE", "meta-llama/llama-3.3-70b-instruct:free", persist=False)
    brain.chat(history, tools=[], use_hybrid=True)
    assert len(cloud_ad.calls[-1]["messages"]) == 4  # full context preserved

    prefs_file = tmp_path / "model_prefs.json"
    save_model_preferences({"hud_mode": "ONLINE", "local_model": "qwen2.5-coder:7b", "cloud_model": "meta-llama/llama-3.3-70b-instruct:free"}, prefs_file)
    loaded = load_model_preferences(prefs_file)
    assert loaded["hud_mode"] == "ONLINE"
    assert loaded["cloud_model"] == "meta-llama/llama-3.3-70b-instruct:free"


# 10 & 11. Streaming and cancellation after switching
@pytest.mark.unit
def test_streaming_and_cancellation_after_model_switch():
    brain, _, _ = _make_test_brain(local_healthy=True, cloud_healthy=True)
    brain.set_hud_provider_mode("ONLINE", "meta-llama/llama-3.3-70b-instruct:free", persist=False)

    sentences = list(brain.stream_chat_sentences([{"role": "user", "content": "Say hi."}], use_hybrid=True))
    assert len(sentences) >= 1
    assert brain.last_provider == "openai_compatible"

    abort = threading.Event()
    abort.set()
    aborted_sentences = list(brain.stream_chat_sentences([{"role": "user", "content": "Say hi."}], abort_event=abort, use_hybrid=True))
    assert aborted_sentences == []


# 12 & 13. Privacy protection and cost-limit enforcement
@pytest.mark.security
def test_privacy_and_cost_limit_enforcement():
    brain, local_ad, cloud_ad = _make_test_brain(local_healthy=True, cloud_healthy=True)
    brain.orchestrator.hybrid_router.cloud_consent_cb = lambda _msg: False
    brain.set_hud_provider_mode("ONLINE", "meta-llama/llama-3.3-70b-instruct:free", persist=False)

    # Sensitive path triggers privacy block when user declines consent
    with pytest.raises(RuntimeError) as priv_exc:
        brain.chat([{"role": "user", "content": r"Read C:\Users\me\.env"}], tools=[], use_hybrid=True)
    assert "privacy" in str(priv_exc.value).lower()
    assert len(cloud_ad.calls) == 0

    # Cost limit reached blocks cloud
    brain.orchestrator.hybrid_router.max_session_cost_usd = 0.01
    brain.orchestrator.hybrid_router.session_cost_usd = 0.02
    with pytest.raises(RuntimeError) as cost_exc:
        brain.chat([{"role": "user", "content": "Hello"}], tools=[], use_hybrid=True)
    assert "cost" in str(cost_exc.value).lower()
    assert len(local_ad.calls) == 0


# 14. HUD status and selected-model display
@pytest.mark.unit
def test_hud_status_and_model_display_queue():
    from hud_ui import JarvisHUD
    try:
        hud = JarvisHUD()
    except Exception as exc:
        pytest.skip(f"Tkinter display unavailable: {exc}")
    try:
        hud.post_ai_status("ONLINE", "meta-llama/llama-3.3-70b-instruct:free", "openai_compatible", "OpenRouter ready")
        items = []
        while not hud.events.empty():
            items.append(hud.events.get_nowait())
        assert any(k == "status_ai" and "ONLINE" in v and "llama-3.3-70b" in v for k, v in items)
    finally:
        hud.root.destroy()
