"""Structured, thread-safe security audit logging with secret redaction."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

_SECRET_KEY_RE = re.compile(r"(token|secret|password|passwd|api_key|apikey|auth|credential|private_key)", re.IGNORECASE)
_SECRET_VALUE_RE = re.compile(r"(sk-or-v1-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]{8,})")


def redact_secrets(value: Any) -> Any:
    """Recursively redact sensitive keys/values and inline API keys before logging."""
    if isinstance(value, dict):
        return {
            k: ("***REDACTED***" if _SECRET_KEY_RE.search(str(k)) else redact_secrets(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item) for item in value]
    if isinstance(value, str):
        scrubbed = _SECRET_VALUE_RE.sub("***REDACTED***", value)
        return scrubbed[:509] + "..." if len(scrubbed) > 512 else scrubbed
    return value


class SecurityAuditLog:
    """Append-only, size-rotated JSONL security audit log."""

    def __init__(self, log_path: Path | str = Path("logs/security_audit.jsonl"), max_bytes: int = 5 * 1024 * 1024) -> None:
        self.log_path = Path(log_path)
        self.max_bytes = max(64 * 1024, max_bytes)
        self._lock = threading.Lock()

    def record(
        self,
        *,
        action: str,
        decision: str,
        risk_level: str = "medium",
        actor: str = "system",
        target: str = "",
        reason: str = "",
        correlation_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Write a single security audit event to disk."""
        entry: Dict[str, Any] = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "correlation_id": correlation_id or "",
            "actor": actor,
            "action": action,
            "risk_level": risk_level,
            "decision": decision,
            "target": target[:256],
            "reason": reason[:512],
        }
        if metadata:
            entry["metadata"] = redact_secrets(metadata)

        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.log_path.exists() and self.log_path.stat().st_size >= self.max_bytes:
                rotated = self.log_path.with_suffix(".jsonl.1")
                if rotated.exists():
                    rotated.unlink()
                self.log_path.rename(rotated)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(line)
        return entry
