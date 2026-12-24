"""
Smart Persistent Cloud Consent Management for J.A.R.V.I.S. 2.0.

Provides granular, revocable, expiring user consent for sending protected
categories (such as local memory or workspace paths) to cloud AI providers,
while enforcing non-negotiable hard security blocks on credentials, tokens,
passwords, and SSH/private keys.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set


class CloudConsentMode(str, Enum):
    ASK_EVERY_TIME = "ask_every_time"
    ALLOW_SESSION = "allow_session"
    REMEMBER = "remember"
    LOCAL_ONLY = "local_only"


# Categories that may be shared if explicitly approved by the user
APPROVABLE_CATEGORIES: Set[str] = {
    "local_memory",
    "workspace_paths",
    "privacy_marked",
}

# Categories that MUST NEVER be transmitted to cloud providers under any consent mode
HARD_BLOCKED_CATEGORIES: Set[str] = {
    "passwords_and_secrets",
    "ssh_and_private_keys",
    "cloud_credentials",
    "inline_tokens",
}

_HARD_BLOCK_PATTERNS: List[tuple[str, re.Pattern[str], str]] = [
    (
        "ssh_and_private_keys",
        re.compile(r"(\.ssh|private_key|id_rsa|id_ed25519|BEGIN\s+(?:RSA|OPENSSH|EC|DSA)?\s*PRIVATE\s+KEY)", re.IGNORECASE),
        "SSH or private cryptographic key material",
    ),
    (
        "cloud_credentials",
        re.compile(r"(\.aws[/\\]credentials|\.aws[/\\]config|aws_secret_access_key|GOOGLE_APPLICATION_CREDENTIALS)", re.IGNORECASE),
        "Cloud provider credential file or key",
    ),
    (
        "passwords_and_secrets",
        re.compile(r"(\.env\b|password\s*[:=]|passwd\s*[:=]|api_key\s*[:=]|secret\s*[:=]|access_token\s*[:=]|client_secret)", re.IGNORECASE),
        "Password, .env file, or secret/token assignment",
    ),
    (
        "inline_tokens",
        re.compile(r"(sk-or-v1-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._-]{12,})"),
        "Inline API key or bearer access token",
    ),
]

_WORKSPACE_PATH_RE = re.compile(r"(c:\\users\\|c:/users/|\\[a-z0-9_.-]+\\)", re.IGNORECASE)


@dataclass(frozen=True)
class ContentClassification:
    """Result of scanning outbound messages for protected or hard-blocked content."""

    categories: List[str] = field(default_factory=list)
    hard_blocked: bool = False
    hard_blocked_reasons: List[str] = field(default_factory=list)
    transmission_summary: str = ""

    @property
    def requires_consent(self) -> bool:
        return bool(self.categories) and not self.hard_blocked


@dataclass(frozen=True)
class CloudConsentRequest:
    """Structured prompt payload passed to the HUD consent dialog."""

    provider: str
    model: str
    categories: List[str]
    reason: str
    transmission_summary: str
    hard_blocked: bool = False


@dataclass(frozen=True)
class CloudConsentResponse:
    """Structured user choice returned from the HUD consent dialog."""

    decision: str  # "allow_once" | "allow_session" | "remember" | "deny_local"
    remember_categories: Optional[List[str]] = None
    remember_provider: Optional[str] = None
    expiry_days: Optional[int] = 30


@dataclass(frozen=True)
class ConsentEvaluation:
    """Final authorization decision for a cloud inference attempt."""

    allowed: bool
    reason: str
    prompted: bool = False
    hard_blocked: bool = False
    categories: List[str] = field(default_factory=list)
    mode_used: str = CloudConsentMode.ASK_EVERY_TIME.value


def classify_sensitive_content(
    messages: Sequence[Dict[str, Any]],
    *,
    privacy_sensitive: bool = False,
    contains_local_memory: bool = False,
) -> ContentClassification:
    """Classify outbound messages without exposing raw secret contents."""
    joined = "\n".join(str(m.get("content", "")) for m in messages)
    categories: List[str] = []
    hard_reasons: List[str] = []

    for cat_name, pattern, label in _HARD_BLOCK_PATTERNS:
        if pattern.search(joined):
            if cat_name not in categories:
                categories.append(cat_name)
            hard_reasons.append(label)

    if contains_local_memory:
        categories.append("local_memory")
    if _WORKSPACE_PATH_RE.search(joined):
        categories.append("workspace_paths")
    if privacy_sensitive and "privacy_marked" not in categories:
        categories.append("privacy_marked")

    hard_blocked = bool(hard_reasons)
    turn_count = len(messages)
    char_count = len(joined)
    if hard_blocked:
        summary = f"Blocked {turn_count} message(s) ({char_count} chars) containing restricted credentials/keys."
    elif categories:
        summary = f"{turn_count} conversation message(s) (~{char_count} chars) tagged with: {', '.join(categories)}."
    else:
        summary = f"{turn_count} ordinary conversation message(s) (~{char_count} chars)."

    return ContentClassification(
        categories=categories,
        hard_blocked=hard_blocked,
        hard_blocked_reasons=hard_reasons,
        transmission_summary=summary,
    )


class CloudConsentManager:
    """Persistent, revocable, category- and provider-aware cloud consent manager."""

    DEFAULT_PATH = Path("data/cloud_consent.json")

    def __init__(
        self,
        prefs_path: Optional[Path | str] = None,
        audit_log: Optional[Any] = None,
    ) -> None:
        self.prefs_path = Path(prefs_path) if prefs_path is not None else self.DEFAULT_PATH
        self.audit_log = audit_log
        self._lock = threading.RLock()
        self._mode: CloudConsentMode = CloudConsentMode.ASK_EVERY_TIME
        self._allowed_providers: Dict[str, Dict[str, Any]] = {}
        self._session_grants: Dict[str, Set[str]] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            try:
                if not self.prefs_path.exists():
                    return
                data = json.loads(self.prefs_path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    return
                raw_mode = str(data.get("mode", CloudConsentMode.ASK_EVERY_TIME.value))
                try:
                    loaded_mode = CloudConsentMode(raw_mode)
                    # Session mode does not carry session grants across restarts
                    self._mode = (
                        CloudConsentMode.ASK_EVERY_TIME
                        if loaded_mode == CloudConsentMode.ALLOW_SESSION
                        else loaded_mode
                    )
                except ValueError:
                    self._mode = CloudConsentMode.ASK_EVERY_TIME

                providers = data.get("allowed_providers") or {}
                if isinstance(providers, dict):
                    cleaned: Dict[str, Dict[str, Any]] = {}
                    for prov, entry in providers.items():
                        if not isinstance(entry, dict):
                            continue
                        cats = [
                            str(c)
                            for c in (entry.get("categories") or [])
                            if str(c) in APPROVABLE_CATEGORIES
                        ]
                        exp = entry.get("expires_at")
                        cleaned[str(prov)] = {
                            "categories": sorted(set(cats)),
                            "expires_at": float(exp) if exp is not None else None,
                            "updated_at": float(entry.get("updated_at") or time.time()),
                        }
                    self._allowed_providers = cleaned
            except Exception:
                self._mode = CloudConsentMode.ASK_EVERY_TIME
                self._allowed_providers = {}

    def _save(self) -> None:
        with self._lock:
            persist_mode = (
                CloudConsentMode.ASK_EVERY_TIME.value
                if self._mode == CloudConsentMode.ALLOW_SESSION
                else self._mode.value
            )
            payload = {
                "mode": persist_mode,
                "allowed_providers": self._allowed_providers,
            }
            self.prefs_path.parent.mkdir(parents=True, exist_ok=True)
            self.prefs_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _audit(self, action: str, decision: str, target: str, reason: str, risk_level: str = "medium") -> None:
        if self.audit_log is None:
            return
        try:
            self.audit_log.record(
                action=action,
                decision=decision,
                risk_level=risk_level,
                actor="cloud_consent_manager",
                target=target,
                reason=reason,
            )
        except Exception:
            pass

    @property
    def mode(self) -> CloudConsentMode:
        with self._lock:
            return self._mode

    def set_mode(self, mode: CloudConsentMode | str) -> None:
        with self._lock:
            self._mode = CloudConsentMode(mode) if isinstance(mode, str) else mode
            self._save()
            self._audit("cloud_consent_mode", self._mode.value, "settings", f"Mode set to {self._mode.value}", risk_level="low")

    def grant_session(self, provider: str, categories: Sequence[str]) -> None:
        with self._lock:
            safe_cats = {c for c in categories if c in APPROVABLE_CATEGORIES}
            self._session_grants.setdefault(provider, set()).update(safe_cats)
            if self._mode == CloudConsentMode.ASK_EVERY_TIME:
                self._mode = CloudConsentMode.ALLOW_SESSION

    def grant_persistent(
        self,
        provider: str,
        categories: Sequence[str],
        *,
        expiry_days: Optional[int] = 30,
    ) -> None:
        with self._lock:
            safe_cats = {c for c in categories if c in APPROVABLE_CATEGORIES}
            existing = set((self._allowed_providers.get(provider) or {}).get("categories") or [])
            merged = sorted(existing | safe_cats)
            expires_at = (time.time() + max(1, int(expiry_days)) * 86400.0) if expiry_days else None
            self._allowed_providers[provider] = {
                "categories": merged,
                "expires_at": expires_at,
                "updated_at": time.time(),
            }
            self._mode = CloudConsentMode.REMEMBER
            self._save()
            self._audit(
                "cloud_consent_grant",
                "remember",
                provider,
                f"Persisted categories={merged}, expiry_days={expiry_days}",
            )

    def revoke_all(self) -> None:
        with self._lock:
            self._session_grants.clear()
            self._allowed_providers.clear()
            self._mode = CloudConsentMode.ASK_EVERY_TIME
            self._save()
            self._audit("cloud_consent_revoke", "revoked", "all", "All cloud permissions revoked", risk_level="low")

    def _is_persistent_covered(self, provider: str, categories: Sequence[str], now: Optional[float] = None) -> bool:
        if self._mode != CloudConsentMode.REMEMBER:
            return False
        entry = self._allowed_providers.get(provider)
        if not entry:
            return False
        expires_at = entry.get("expires_at")
        cur = time.time() if now is None else now
        if expires_at is not None and cur >= float(expires_at):
            return False
        allowed_cats = set(entry.get("categories") or [])
        return all(c in allowed_cats for c in categories)

    def _is_session_covered(self, provider: str, categories: Sequence[str]) -> bool:
        sess = self._session_grants.get(provider)
        if not sess:
            return False
        return all(c in sess for c in categories)

    def evaluate(
        self,
        *,
        provider: str,
        model: str,
        classification: ContentClassification,
        interactive_cb: Optional[Callable[[Any], Any]] = None,
        now: Optional[float] = None,
    ) -> ConsentEvaluation:
        """Evaluate whether cloud transmission is permitted under security and consent rules."""
        with self._lock:
            # 1. Non-negotiable hard security block (passwords, tokens, SSH/private keys)
            if classification.hard_blocked:
                reason = f"Hard security block: {'; '.join(classification.hard_blocked_reasons)}. Keeping request local."
                self._audit("cloud_transmission", "hard_blocked", f"{provider}/{model}", reason, risk_level="high")
                return ConsentEvaluation(
                    allowed=False,
                    reason=reason,
                    prompted=False,
                    hard_blocked=True,
                    categories=list(classification.categories),
                    mode_used=self._mode.value,
                )

            # 2. Local-only mode blocks all protected cloud sharing
            if self._mode == CloudConsentMode.LOCAL_ONLY:
                reason = "Cloud sharing disabled (Local-Only privacy mode active)."
                self._audit("cloud_transmission", "denied_local_only", f"{provider}/{model}", reason, risk_level="low")
                return ConsentEvaluation(
                    allowed=False,
                    reason=reason,
                    prompted=False,
                    categories=list(classification.categories),
                    mode_used=self._mode.value,
                )

            if not classification.categories:
                return ConsentEvaluation(
                    allowed=True,
                    reason="No protected categories detected.",
                    prompted=False,
                    categories=[],
                    mode_used=self._mode.value,
                )

            # 3. Check active session grants
            if self._is_session_covered(provider, classification.categories):
                return ConsentEvaluation(
                    allowed=True,
                    reason=f"Covered by active session consent for {provider}.",
                    prompted=False,
                    categories=list(classification.categories),
                    mode_used=CloudConsentMode.ALLOW_SESSION.value,
                )

            # 4. Check persisted preference (provider + categories + non-expired)
            if self._is_persistent_covered(provider, classification.categories, now=now):
                return ConsentEvaluation(
                    allowed=True,
                    reason=f"Covered by saved consent preference for {provider}.",
                    prompted=False,
                    categories=list(classification.categories),
                    mode_used=CloudConsentMode.REMEMBER.value,
                )

            # 5. Prompt user for explicit consent
            if interactive_cb is None:
                reason = "Cloud consent required but no interactive prompt is available; keeping local."
                self._audit("cloud_transmission", "denied_no_prompt", f"{provider}/{model}", reason)
                return ConsentEvaluation(
                    allowed=False,
                    reason=reason,
                    prompted=False,
                    categories=list(classification.categories),
                    mode_used=self._mode.value,
                )

            req = CloudConsentRequest(
                provider=provider,
                model=model,
                categories=list(classification.categories),
                reason=f"Protected context detected ({', '.join(classification.categories)}) before sending to {provider}.",
                transmission_summary=classification.transmission_summary,
                hard_blocked=False,
            )

            try:
                raw_reply = interactive_cb(req)
            except TypeError:
                raw_reply = interactive_cb(req.reason)

            # Support both structured CloudConsentResponse and legacy bool callbacks
            if isinstance(raw_reply, CloudConsentResponse):
                decision = raw_reply.decision
                cats = raw_reply.remember_categories or classification.categories
                target_prov = raw_reply.remember_provider or provider
                exp_days = raw_reply.expiry_days
            elif isinstance(raw_reply, bool):
                decision = "allow_once" if raw_reply else "deny_local"
                cats = classification.categories
                target_prov = provider
                exp_days = 30
            else:
                decision = "deny_local"
                cats = classification.categories
                target_prov = provider
                exp_days = 30

            if decision == "allow_once":
                self._audit("cloud_transmission", "allow_once", f"{provider}/{model}", f"Categories={classification.categories}")
                return ConsentEvaluation(True, "Allowed once by user.", prompted=True, categories=list(classification.categories), mode_used=self._mode.value)

            if decision == "allow_session":
                self.grant_session(target_prov, cats)
                self._audit("cloud_transmission", "allow_session", f"{provider}/{model}", f"Categories={cats}")
                return ConsentEvaluation(True, "Allowed for this session by user.", prompted=True, categories=list(classification.categories), mode_used=CloudConsentMode.ALLOW_SESSION.value)

            if decision == "remember":
                self.grant_persistent(target_prov, cats, expiry_days=exp_days)
                return ConsentEvaluation(True, "Allowed and saved to persistent preferences.", prompted=True, categories=list(classification.categories), mode_used=CloudConsentMode.REMEMBER.value)

            self._audit("cloud_transmission", "denied_by_user", f"{provider}/{model}", f"Categories={classification.categories}")
            return ConsentEvaluation(
                allowed=False,
                reason="User declined cloud sharing; keeping request local.",
                prompted=True,
                categories=list(classification.categories),
                mode_used=self._mode.value,
            )

    def get_status_snapshot(self) -> Dict[str, Any]:
        """Return safe, non-secret consent status for HUD Settings display."""
        with self._lock:
            now = time.time()
            providers_info: Dict[str, Dict[str, Any]] = {}
            for prov, entry in self._allowed_providers.items():
                exp = entry.get("expires_at")
                expired = bool(exp is not None and now >= float(exp))
                providers_info[prov] = {
                    "categories": list(entry.get("categories") or []),
                    "expires_at": exp,
                    "expired": expired,
                }
            return {
                "mode": self._mode.value,
                "allowed_providers": providers_info,
                "session_grants": {p: sorted(c) for p, c in self._session_grants.items()},
            }
