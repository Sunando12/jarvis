"""Production observability, stage latency profiling, and structured telemetry."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional


from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Union


@dataclass
class StageTiming:
    stage_name: str
    duration_ms: float
    metadata: Dict[str, Any] = field(default_factory=dict)


class StageProfiler:
    """Measures fine-grained per-stage latencies and records structured JSONL events."""

    def __init__(
        self,
        telemetry_file: Optional[Union[Path, str]] = None,
        logger: Optional[logging.Logger] = None,
        log_file: Optional[Union[Path, str]] = None,
    ) -> None:
        target = log_file or telemetry_file
        self.telemetry_file = Path(target) if target else Path("logs/telemetry.jsonl")
        self.telemetry_file.parent.mkdir(parents=True, exist_ok=True)
        self.logger = logger or logging.getLogger("JARVIS.Telemetry")
        self._stages: Dict[str, float] = {}
        self._start_time: float = time.monotonic()
        self._active_stages: Dict[str, float] = {}

    @contextmanager
    def measure(self, name: str):
        """Context manager to measure latency of an operational stage."""
        self.start_stage(name)
        try:
            yield
        finally:
            self.end_stage(name)

    def start_stage(self, name: str) -> None:
        self._active_stages[name] = time.monotonic()

    def end_stage(self, name: str) -> float:
        start = self._active_stages.pop(name, None)
        if start is None:
            return 0.0
        duration_ms = round((time.monotonic() - start) * 1000, 2)
        self._stages[name] = duration_ms
        return duration_ms

    def record_stage(self, name: str, duration_ms: float) -> None:
        self._stages[name] = round(duration_ms, 2)

    def total_duration_ms(self) -> float:
        return round((time.monotonic() - self._start_time) * 1000, 2)

    def format_perf_summary(self) -> str:
        """Produce a concise string for HUD diagnostic logs."""
        parts = [f"{k}={v:.0f}ms" for k, v in self._stages.items()]
        parts.append(f"total={self.total_duration_ms():.0f}ms")
        return "[PERF] " + " | ".join(parts)

    def flush(
        self,
        event_name: str = "request",
        request_text: str = "",
        ok: bool = True,
        model: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Convenience flush wrapper recording to JSONL."""
        return self.flush_event(
            command=request_text,
            intent=event_name,
            ok=ok,
            model=model,
            extra=kwargs if kwargs else None,
        )

    def flush_event(
        self,
        command: str,
        intent: str,
        ok: bool,
        model: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Serialize event to structured JSONL line."""
        event: Dict[str, Any] = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "command": command[:200],
            "intent": intent,
            "event": intent,
            "stages": {f"{k}_ms": v for k, v in self._stages.items()},
            "ok": ok,
            "model": model or "none",
            "stages_ms": dict(self._stages),
            "total_ms": self.total_duration_ms(),
        }
        if extra:
            event["extra"] = extra

        try:
            with open(self.telemetry_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
        except Exception as exc:
            self.logger.warning(f"Failed to record telemetry event: {exc}")

        return event
