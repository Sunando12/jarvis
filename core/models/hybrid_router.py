"""Centralized Intelligent Hybrid AI Router for J.A.R.V.I.S. 2.0.

Routes requests across local (Ollama) and optional cloud (OpenAI-compatible)
models using task complexity, privacy sensitivity, network/provider health,
hardware capability, cost budgets, and user routing mode preferences.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.models.registry import ModelCapability, ModelCapabilityRegistry
from core.security.cloud_consent import (
    CloudConsentManager,
    CloudConsentResponse,
    classify_sensitive_content,
)


class HybridRoutingMode(str, Enum):
    LOCAL_FIRST = "local_first"
    CLOUD_FIRST = "cloud_first"
    AUTOMATIC_HYBRID = "automatic_hybrid"
    OFFLINE_ONLY = "offline_only"
    MANUAL = "manual"


@dataclass(frozen=True)
class RoutingDecision:
    primary_model: str
    provider: str
    is_local: bool
    fallback_models: List[str] = field(default_factory=list)
    reason: str = ""
    privacy_blocked_cloud: bool = False
    budget_blocked_cloud: bool = False


_SENSITIVE_CONTENT_RE = re.compile(
    r"(\.ssh|\.aws|\.env|password|secret|api_key|private_key|c:\\users\\|c:/users/|\\[a-z]+\\)",
    re.IGNORECASE,
)


class HybridRouter:
    """Selects optimal local or cloud models with strict privacy and cost guardrails."""

    def __init__(
        self,
        registry: Optional[ModelCapabilityRegistry] = None,
        mode: HybridRoutingMode = HybridRoutingMode.LOCAL_FIRST,
        max_session_cost_usd: float = 1.00,
        manual_model: Optional[str] = None,
        cloud_consent_cb: Optional[Callable[[Any], Any]] = None,
        strict_provider: bool = False,
        consent_manager: Optional[CloudConsentManager] = None,
    ) -> None:
        self.registry = registry or ModelCapabilityRegistry()
        self.mode = mode
        self.max_session_cost_usd = max(0.0, float(max_session_cost_usd))
        self.manual_model = manual_model
        self.cloud_consent_cb = cloud_consent_cb or (lambda _prompt: False)
        self.strict_provider = strict_provider
        self.consent_manager = consent_manager
        self.session_cost_usd: float = 0.0

    def set_mode(
        self,
        mode: HybridRoutingMode | str,
        manual_model: Optional[str] = None,
        strict_provider: Optional[bool] = None,
    ) -> None:
        self.mode = HybridRoutingMode(mode) if isinstance(mode, str) else mode
        if manual_model is not None:
            self.manual_model = manual_model
        if strict_provider is not None:
            self.strict_provider = bool(strict_provider)

    def record_cost(self, model_name: str, prompt_tokens: int, completion_tokens: int) -> float:
        cap = self.registry.get(model_name)
        if cap is None or cap.is_local:
            return 0.0
        cost = (
            (prompt_tokens / 1000.0) * cap.cost_per_1k_prompt_usd
            + (completion_tokens / 1000.0) * cap.cost_per_1k_completion_usd
        )
        self.session_cost_usd += cost
        return cost

    @staticmethod
    def is_privacy_sensitive(
        messages: Sequence[Dict[str, Any]],
        *,
        privacy_sensitive: bool = False,
        contains_local_memory: bool = False,
    ) -> bool:
        if privacy_sensitive or contains_local_memory:
            return True
        joined = " ".join(str(m.get("content", "")) for m in messages)
        return bool(_SENSITIVE_CONTENT_RE.search(joined))

    def select_route(
        self,
        messages: Sequence[Dict[str, Any]],
        *,
        complexity: str = "fast",  # "fast" | "heavy"
        require_tools: bool = False,
        require_vision: bool = False,
        privacy_sensitive: bool = False,
        contains_local_memory: bool = False,
        local_available: bool = True,
        cloud_available: bool = False,
    ) -> RoutingDecision:
        """Determine primary model, provider, and bounded fallback chain."""
        sensitive = self.is_privacy_sensitive(
            messages,
            privacy_sensitive=privacy_sensitive,
            contains_local_memory=contains_local_memory,
        )
        budget_exceeded = self.session_cost_usd >= self.max_session_cost_usd

        all_caps = self.registry.list_models()
        local_caps = [c for c in all_caps if c.is_local and (not require_tools or c.supports_tools) and (not require_vision or c.supports_vision)]
        cloud_caps = [c for c in all_caps if not c.is_local and (not require_tools or c.supports_tools) and (not require_vision or c.supports_vision)]

        def _pick(caps: List[ModelCapability], tier: str) -> Optional[ModelCapability]:
            if not caps:
                return None
            tier_m = [c for c in caps if c.tier == tier]
            pool = tier_m if tier_m else caps
            return pool[0]

        local_pick = _pick(local_caps, complexity) or ModelCapability(name="qwen2.5-coder:7b", provider="ollama", is_local=True)
        cloud_pick = _pick(cloud_caps, complexity)

        # Check whether cloud is permitted at all
        classification = classify_sensitive_content(
            messages,
            privacy_sensitive=privacy_sensitive,
            contains_local_memory=contains_local_memory,
        )
        cloud_permitted = bool(cloud_available and cloud_pick is not None and not budget_exceeded)
        privacy_blocked = False
        privacy_reason = ""
        if cloud_permitted and (classification.hard_blocked or sensitive):
            if self.consent_manager is not None:
                ev = self.consent_manager.evaluate(
                    provider=cloud_pick.provider,
                    model=cloud_pick.name,
                    classification=classification,
                    interactive_cb=self.cloud_consent_cb,
                )
                if not ev.allowed:
                    cloud_permitted = False
                    privacy_blocked = True
                    privacy_reason = ev.reason
            elif classification.hard_blocked:
                cloud_permitted = False
                privacy_blocked = True
                privacy_reason = f"Hard security block: {'; '.join(classification.hard_blocked_reasons)}"
            else:
                reply = self.cloud_consent_cb("Sensitive or local-memory content detected. Allow sending to cloud AI provider?")
                approved = (
                    reply.decision in {"allow_once", "allow_session", "remember"}
                    if isinstance(reply, CloudConsentResponse)
                    else bool(reply)
                )
                if not approved:
                    cloud_permitted = False
                    privacy_blocked = True
                    privacy_reason = "privacy consent declined"

        # 1. OFFLINE_ONLY
        if self.mode == HybridRoutingMode.OFFLINE_ONLY:
            return RoutingDecision(
                primary_model=local_pick.name,
                provider=local_pick.provider,
                is_local=True,
                fallback_models=[],
                reason="Offline-only mode active",
                privacy_blocked_cloud=privacy_blocked,
                budget_blocked_cloud=budget_exceeded,
            )

        # 2. MANUAL
        if self.mode == HybridRoutingMode.MANUAL and self.manual_model:
            cap = self.registry.get(self.manual_model)
            is_loc = cap.is_local if cap else True
            prov = cap.provider if cap else "ollama"
            if not is_loc and not cloud_permitted:
                if self.strict_provider:
                    why = "privacy consent declined" if privacy_blocked else ("session cost limit reached" if budget_exceeded else "cloud provider unavailable or unconfigured")
                    return RoutingDecision(
                        primary_model=self.manual_model,
                        provider=prov,
                        is_local=False,
                        fallback_models=[],
                        reason=f"Online model '{self.manual_model}' blocked ({why}).",
                        privacy_blocked_cloud=privacy_blocked,
                        budget_blocked_cloud=budget_exceeded,
                    )
                return RoutingDecision(
                    primary_model=local_pick.name,
                    provider=local_pick.provider,
                    is_local=True,
                    fallback_models=[],
                    reason="Manual cloud model blocked by privacy/budget/network; fell back to local.",
                    privacy_blocked_cloud=privacy_blocked,
                    budget_blocked_cloud=budget_exceeded,
                )
            fb_manual = [] if self.strict_provider else ([local_pick.name] if not is_loc and local_available else [])
            return RoutingDecision(
                primary_model=self.manual_model,
                provider=prov,
                is_local=is_loc,
                fallback_models=fb_manual,
                reason="Manual model selection",
            )

        # 3. CLOUD_FIRST (or strict ONLINE mode)
        if self.mode == HybridRoutingMode.CLOUD_FIRST:
            if cloud_permitted and cloud_pick is not None:
                fb_cloud = [] if self.strict_provider else ([local_pick.name] if local_available else [])
                return RoutingDecision(
                    primary_model=cloud_pick.name,
                    provider=cloud_pick.provider,
                    is_local=False,
                    fallback_models=fb_cloud,
                    reason="Cloud-first mode",
                )
            if self.strict_provider:
                why = "privacy consent declined" if privacy_blocked else ("session cost limit reached" if budget_exceeded else "cloud provider unavailable or unconfigured")
                return RoutingDecision(
                    primary_model=cloud_pick.name if cloud_pick else "",
                    provider="openai_compatible",
                    is_local=False,
                    fallback_models=[],
                    reason=f"Online mode blocked ({why}).",
                    privacy_blocked_cloud=privacy_blocked,
                    budget_blocked_cloud=budget_exceeded,
                )
            return RoutingDecision(
                primary_model=local_pick.name,
                provider=local_pick.provider,
                is_local=True,
                fallback_models=[],
                reason="Cloud unavailable/blocked; using local fallback",
                privacy_blocked_cloud=privacy_blocked,
                budget_blocked_cloud=budget_exceeded,
            )

        # 4. AUTOMATIC_HYBRID
        if self.mode == HybridRoutingMode.AUTOMATIC_HYBRID:
            if not local_available and cloud_permitted and cloud_pick is not None:
                return RoutingDecision(
                    primary_model=cloud_pick.name,
                    provider=cloud_pick.provider,
                    is_local=False,
                    fallback_models=[],
                    reason="Automatic hybrid routed to cloud because local Ollama is unavailable",
                )
            if complexity == "heavy" and cloud_permitted and cloud_pick is not None:
                return RoutingDecision(
                    primary_model=cloud_pick.name,
                    provider=cloud_pick.provider,
                    is_local=False,
                    fallback_models=[local_pick.name] if local_available else [],
                    reason="Automatic hybrid routed heavy non-sensitive task to cloud",
                )
            fb = [cloud_pick.name] if (cloud_permitted and cloud_pick is not None and not local_available) else []
            return RoutingDecision(
                primary_model=local_pick.name,
                provider=local_pick.provider,
                is_local=True,
                fallback_models=fb,
                reason="Automatic hybrid selected local model",
                privacy_blocked_cloud=privacy_blocked,
                budget_blocked_cloud=budget_exceeded,
            )

        # 5. LOCAL_FIRST (default)
        fb_list = [cloud_pick.name] if (not local_available and cloud_permitted and cloud_pick is not None) else []
        primary = local_pick if (local_available or not fb_list) else cloud_pick
        assert primary is not None
        return RoutingDecision(
            primary_model=primary.name,
            provider=primary.provider,
            is_local=primary.is_local,
            fallback_models=fb_list,
            reason="Local-first mode",
            privacy_blocked_cloud=privacy_blocked,
            budget_blocked_cloud=budget_exceeded,
        )


DEFAULT_PREFS_PATH = Path("data/model_preferences.json")


def load_model_preferences(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load persisted HUD provider mode and preferred models (never stores secrets)."""
    target = Path(path) if path is not None else DEFAULT_PREFS_PATH
    try:
        if target.exists():
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {"hud_mode": "AUTO", "local_model": "", "cloud_model": ""}


def save_model_preferences(prefs: Dict[str, Any], path: Optional[Path] = None) -> None:
    """Persist safe HUD provider mode and model preferences to disk."""
    target = Path(path) if path is not None else DEFAULT_PREFS_PATH
    safe = {
        "hud_mode": str(prefs.get("hud_mode", "AUTO")).upper(),
        "local_model": str(prefs.get("local_model", "")),
        "cloud_model": str(prefs.get("cloud_model", "")),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(safe, indent=2), encoding="utf-8")
