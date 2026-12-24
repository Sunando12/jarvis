"""Production observability, correlation-ID tracing, stage latency profiling, and structured telemetry."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.security.audit_log import redact_secrets


class ErrorCategory(str, Enum):
    NONE = "none"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    SECURITY_DENIED = "security_denied"
    VALIDATION = "validation"
    NETWORK = "network"
    TOOL_FAILURE = "tool_failure"
    INTERNAL = "internal"


def classify_error(exc: Optional[BaseException | str]) -> ErrorCategory:
    if exc is None:
        return ErrorCategory.NONE
    msg = str(exc).lower()
    if isinstance(exc, TimeoutError) or "timeout" in msg or "timed out" in msg:
        return ErrorCategory.TIMEOUT
    if isinstance(exc, InterruptedError) or "cancel" in msg or "abort" in msg:
        return ErrorCategory.CANCELLED
    if "sandbox" in msg or "denied" in msg or "permission" in msg or "restricted" in msg:
        return ErrorCategory.SECURITY_DENIED
    if "validation" in msg or "schema" in msg:
        return ErrorCategory.VALIDATION
    if "url" in msg or "connection" in msg or "network" in msg or "ollama" in msg:
        return ErrorCategory.NETWORK
    if "tool" in msg or "action" in msg:
        return ErrorCategory.TOOL_FAILURE
    return ErrorCategory.INTERNAL


@dataclass
class StageTiming:
    stage_name: str
    duration_ms: float
    span_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    parent_span_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


class StageProfiler:
    """Measures fine-grained per-stage latencies, spans, and metrics as structured JSONL events."""

    _WRITE_LOCK = threading.Lock()

    def __init__(
        self,
        telemetry_file: Optional[Union[Path, str]] = None,
        logger: Optional[logging.Logger] = None,
        log_file: Optional[Union[Path, str]] = None,
        correlation_id: Optional[str] = None,
        max_bytes: int = 5 * 1024 * 1024,
    ) -> None:
        target = log_file or telemetry_file
        self.telemetry_file = Path(target) if target else Path("logs/telemetry.jsonl")
        self.telemetry_file.parent.mkdir(parents=True, exist_ok=True)
        self.logger = logger or logging.getLogger("JARVIS.Telemetry")
        self.correlation_id = correlation_id or uuid.uuid4().hex[:12]
        self.max_bytes = max(64 * 1024, max_bytes)
        self._stages: Dict[str, float] = {}
        self._spans: List[Dict[str, Any]] = []
        self._metrics: Dict[str, Dict[str, Any]] = {}
        self._start_time: float = time.monotonic()
        self._active_stages: Dict[str, tuple[float, str]] = {}

    @contextmanager
    def measure(self, name: str, metadata: Optional[Dict[str, Any]] = None):
        """Context manager to measure latency of an operational stage."""
        span_id = self.start_stage(name)
        try:
            yield span_id
        finally:
            self.end_stage(name, metadata=metadata)

    def start_stage(self, name: str) -> str:
        span_id = uuid.uuid4().hex[:8]
        self._active_stages[name] = (time.monotonic(), span_id)
        return span_id

    def end_stage(self, name: str, metadata: Optional[Dict[str, Any]] = None) -> float:
        entry = self._active_stages.pop(name, None)
        if entry is None:
            return 0.0
        start, span_id = entry
        duration_ms = round((time.monotonic() - start) * 1000, 2)
        self._stages[name] = duration_ms
        self._spans.append({
            "span_id": span_id,
            "stage": name,
            "duration_ms": duration_ms,
            **({"metadata": redact_secrets(metadata)} if metadata else {}),
        })
        return duration_ms

    def record_stage(self, name: str, duration_ms: float) -> None:
        self._stages[name] = round(duration_ms, 2)

    def record_metric(self, name: str, value: float, unit: str = "", tags: Optional[Dict[str, Any]] = None) -> None:
        self._metrics[name] = {
            "value": value,
            "unit": unit,
            **({"tags": redact_secrets(tags)} if tags else {}),
        }

    def total_duration_ms(self) -> float:
        return round((time.monotonic() - self._start_time) * 1000, 2)

    def format_perf_summary(self) -> str:
        """Produce a concise string for HUD diagnostic logs."""
        parts = [f"{k}={v:.0f}ms" for k, v in self._stages.items()]
        parts.append(f"total={self.total_duration_ms():.0f}ms")
        return f"[PERF:{self.correlation_id}] " + " | ".join(parts)

    def flush(
        self,
        event_name: str = "request",
        request_text: str = "",
        ok: bool = True,
        model: Optional[str] = None,
        error_category: ErrorCategory = ErrorCategory.NONE,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Convenience flush wrapper recording to JSONL."""
        return self.flush_event(
            command=request_text,
            intent=event_name,
            ok=ok,
            model=model,
            error_category=error_category,
            extra=kwargs if kwargs else None,
        )

    def flush_event(
        self,
        command: str,
        intent: str,
        ok: bool,
        model: Optional[str] = None,
        error_category: ErrorCategory = ErrorCategory.NONE,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Serialize event to structured JSONL line with rotation and secret redaction."""
        event: Dict[str, Any] = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "correlation_id": self.correlation_id,
            "command": command[:200],
            "intent": intent,
            "event": intent,
            "stages": {f"{k}_ms": v for k, v in self._stages.items()},
            "spans": list(self._spans),
            "metrics": dict(self._metrics),
            "ok": ok,
            "error_category": error_category.value,
            "model": model or "none",
            "stages_ms": dict(self._stages),
            "total_ms": self.total_duration_ms(),
        }
        if extra:
            event["extra"] = redact_secrets(extra)

        line = json.dumps(event, ensure_ascii=False) + "\n"
        try:
            with self._WRITE_LOCK:
                if self.telemetry_file.exists() and self.telemetry_file.stat().st_size >= self.max_bytes:
                    rotated = self.telemetry_file.with_suffix(".jsonl.1")
                    if rotated.exists():
                        rotated.unlink()
                    self.telemetry_file.rename(rotated)
                with open(self.telemetry_file, "a", encoding="utf-8") as f:
                    f.write(line)
        except Exception as exc:
            self.logger.warning(f"Failed to record telemetry event: {exc}")

        self._export_otlp_optional(event)
        return event

    @staticmethod
    def _export_otlp_optional(event: Dict[str, Any]) -> None:
        """Emit an OpenTelemetry span if JARVIS_OTLP_ENDPOINT is configured and SDK is installed."""
        endpoint = os.environ.get("JARVIS_OTLP_ENDPOINT", "").strip()
        if not endpoint:
            return
        try:
            from opentelemetry import trace  # type: ignore
            tracer = trace.get_tracer("jarvis.telemetry")
            with tracer.start_as_current_span(str(event.get("event", "request"))) as span:
                span.set_attribute("jarvis.correlation_id", str(event.get("correlation_id", "")))
                span.set_attribute("jarvis.ok", bool(event.get("ok", True)))
                span.set_attribute("jarvis.total_ms", float(event.get("total_ms", 0.0)))
        except Exception:
            pass
