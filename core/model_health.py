"""Real-time local Ollama model health, runtime status, and latency engine for J.A.R.V.I.S.

Polls local Ollama endpoint non-blockingly to track:
- Every configured or installed model (e.g. qwen2.5-coder:7b, qwen3.8-27b-64k:latest, etc.)
- Status: LOADED IN MEMORY (with VRAM size), AVAILABLE, MISSING, ERROR / UNREACHABLE
- Assigned Tier/Role: FAST TIER, HEAVY TIER, FALLBACK, IDLE
- Live round-trip response latency (ms) measured via non-destructive /api/show or ping
- Strict No-Guessing Rule: Reports exact numbers from Ollama API or None / 'N/A' on error.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from config import SETTINGS

logger = logging.getLogger("jarvis.model_health")


@dataclass
class ModelHealthInfo:
    name: str
    role: str = "IDLE"  # "FAST TIER", "HEAVY TIER", "FALLBACK", "IDLE"
    status: str = "UNKNOWN"  # "LOADED IN MEMORY", "AVAILABLE", "MISSING", "ERROR / UNREACHABLE"
    size_bytes: int = 0
    vram_bytes: int = 0
    latency_ms: Optional[float] = None
    last_check_ts: float = 0.0
    error: Optional[str] = None
    parameter_size: str = ""
    quantization_level: str = ""

    @property
    def is_loaded(self) -> bool:
        return self.status == "LOADED IN MEMORY"

    @property
    def is_available(self) -> bool:
        return self.status in ("LOADED IN MEMORY", "AVAILABLE")

    @property
    def size_gb(self) -> float:
        return round(self.size_bytes / (1024 ** 3), 2) if self.size_bytes > 0 else 0.0

    @property
    def vram_gb(self) -> float:
        return round(self.vram_bytes / (1024 ** 3), 2) if self.vram_bytes > 0 else 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "status": self.status,
            "size_gb": self.size_gb,
            "vram_gb": self.vram_gb,
            "latency_ms": round(self.latency_ms, 1) if self.latency_ms is not None else None,
            "error": self.error,
            "last_check_ts": self.last_check_ts,
            "parameter_size": self.parameter_size,
            "quantization_level": self.quantization_level,
        }


class ModelHealthTracker:
    """Non-blocking background tracker for Ollama model health and latency."""

    def __init__(
        self,
        endpoint: Optional[str] = None,
        poll_interval_s: float = 6.0,
        fast_model: Optional[str] = None,
        heavy_model: Optional[str] = None,
        fallback_candidates: Optional[Sequence[str]] = None,
    ) -> None:
        self.endpoint = (endpoint or getattr(SETTINGS, "ollama_url", "http://127.0.0.1:11434")).rstrip("/")
        self.fallback_endpoint = getattr(SETTINGS, "ollama_fallback_url", "http://localhost:11434").rstrip("/")
        self.poll_interval_s = max(2.0, poll_interval_s)
        self.fast_model = fast_model or getattr(SETTINGS, "fast_model", "qwen2.5-coder:7b")
        self.heavy_model = heavy_model or getattr(SETTINGS, "heavy_model", "qwen3.8-27b-64k:latest")
        self.fallback_candidates = list(
            fallback_candidates or (
                "qwen2.5-coder:7b",
                "qwen3-coder:latest",
                "qwen3.8-27b-64k:latest",
                "qwen3-coder-32k:latest",
            )
        )

        self._lock = threading.Lock()
        self._models: Dict[str, ModelHealthInfo] = {}
        self._server_online = False
        self._last_server_error: Optional[str] = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start the background polling thread if not already running."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="JarvisModelHealth", daemon=True)
        self._thread.start()
        logger.info("ModelHealthTracker background thread started.")

    def stop(self) -> None:
        """Stop background polling cleanly."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        logger.info("ModelHealthTracker background thread stopped.")

    def _determine_role(self, model_name: str) -> str:
        """Assign role based on model router configuration."""
        if model_name == self.fast_model:
            return "FAST TIER"
        if model_name == self.heavy_model:
            return "HEAVY TIER"
        if model_name in self.fallback_candidates:
            return "FALLBACK"
        return "IDLE"

    def _http_get(self, path: str, timeout: float = 3.0) -> Optional[dict]:
        """Perform a safe, non-blocking HTTP GET against Ollama endpoints."""
        endpoints = [self.endpoint]
        if self.fallback_endpoint and self.fallback_endpoint != self.endpoint:
            endpoints.append(self.fallback_endpoint)

        for base in endpoints:
            url = f"{base}{path}"
            req = urllib.request.Request(url, headers={"User-Agent": "Jarvis-ModelHealth/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if resp.status == 200:
                        return json.loads(resp.read().decode("utf-8"))
            except Exception:
                continue
        return None

    def _http_post(self, path: str, data: dict, timeout: float = 4.0) -> tuple[Optional[dict], Optional[float]]:
        """Perform a safe HTTP POST and measure roundtrip latency in ms."""
        payload = json.dumps(data).encode("utf-8")
        endpoints = [self.endpoint]
        if self.fallback_endpoint and self.fallback_endpoint != self.endpoint:
            endpoints.append(self.fallback_endpoint)

        for base in endpoints:
            url = f"{base}{path}"
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "Jarvis-ModelHealth/1.0"},
            )
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    latency = (time.perf_counter() - t0) * 1000.0
                    if resp.status == 200:
                        return json.loads(resp.read().decode("utf-8")), latency
            except Exception:
                continue
        return None, None

    def poll_once(self) -> None:
        """Execute one complete health check cycle across Ollama API."""
        now = time.time()
        # 1. Fetch tags (installed models)
        tags_data = self._http_get("/api/tags", timeout=3.5)
        if tags_data is None:
            with self._lock:
                self._server_online = False
                self._last_server_error = "Ollama daemon unreachable"
                for info in self._models.values():
                    info.status = "ERROR / UNREACHABLE"
                    info.error = "Daemon unreachable"
                    info.last_check_ts = now
            return

        with self._lock:
            self._server_online = True
            self._last_server_error = None

        installed_models: Dict[str, dict] = {}
        for item in tags_data.get("models", []):
            name = item.get("name", "")
            if name:
                installed_models[name] = item

        # 2. Fetch running models (/api/ps)
        ps_data = self._http_get("/api/ps", timeout=3.5)
        running_models: Dict[str, dict] = {}
        if ps_data:
            for item in ps_data.get("models", []):
                name = item.get("name", "")
                if name:
                    running_models[name] = item

        # 3. Compile all models we care about: configured fast/heavy/fallbacks + installed
        target_names = set(self.fallback_candidates)
        target_names.add(self.fast_model)
        target_names.add(self.heavy_model)
        target_names.update(installed_models.keys())

        updated: Dict[str, ModelHealthInfo] = {}

        for name in target_names:
            role = self._determine_role(name)
            is_installed = name in installed_models
            is_running = name in running_models

            if not is_installed:
                updated[name] = ModelHealthInfo(
                    name=name,
                    role=role,
                    status="MISSING",
                    error="Not pulled in Ollama",
                    last_check_ts=now,
                )
                continue

            inst_meta = installed_models[name]
            size_bytes = inst_meta.get("size", 0)
            details = inst_meta.get("details", {})
            param_size = details.get("parameter_size", "")
            quant = details.get("quantization_level", "")

            if is_running:
                run_meta = running_models[name]
                vram_bytes = run_meta.get("size_vram", 0)
                status = "LOADED IN MEMORY"
            else:
                vram_bytes = 0
                status = "AVAILABLE"

            # Measure latency via non-destructive /api/show (lightweight, doesn't load model weights)
            show_resp, latency_ms = self._http_post("/api/show", {"name": name}, timeout=3.0)

            updated[name] = ModelHealthInfo(
                name=name,
                role=role,
                status=status,
                size_bytes=size_bytes,
                vram_bytes=vram_bytes,
                latency_ms=latency_ms,
                last_check_ts=now,
                parameter_size=param_size,
                quantization_level=quant,
            )

        with self._lock:
            self._models = updated

    def _run_loop(self) -> None:
        """Continuous polling loop running in the daemon thread."""
        while not self._stop_event.is_set():
            try:
                self.poll_once()
            except Exception as exc:
                logger.debug(f"Transient error in ModelHealthTracker poll: {exc}")
            self._stop_event.wait(self.poll_interval_s)

    def get_snapshot(self) -> Dict[str, ModelHealthInfo]:
        """Return a thread-safe copy of the latest health snapshot."""
        with self._lock:
            return dict(self._models)

    def get_model_health(self, model_name: str) -> Optional[ModelHealthInfo]:
        """Retrieve health info for a specific model."""
        with self._lock:
            return self._models.get(model_name)

    def is_server_online(self) -> bool:
        """Check if local Ollama daemon is reachable."""
        with self._lock:
            return self._server_online

    def get_fast_model_health(self) -> Optional[ModelHealthInfo]:
        """Get health of the configured fast-tier model."""
        return self.get_model_health(self.fast_model)

    def get_heavy_model_health(self) -> Optional[ModelHealthInfo]:
        """Get health of the configured heavy-tier model."""
        return self.get_model_health(self.heavy_model)

    def format_summary(self) -> str:
        """Produce a clean human-readable multi-line summary of model health."""
        snapshot = self.get_snapshot()
        if not snapshot:
            return "Model Health: No telemetry collected yet."

        lines = ["=== J.A.R.V.I.S. MODEL HEALTH MATRIX ==="]
        for name, info in sorted(snapshot.items(), key=lambda kv: (kv[1].role != "FAST TIER", kv[1].role != "HEAVY TIER", kv[0])):
            lat = f"{info.latency_ms:.0f}ms" if info.latency_ms is not None else "N/A"
            vram = f"{info.vram_gb:.1f}GB VRAM" if info.vram_gb > 0 else (f"{info.size_gb:.1f}GB disk" if info.size_gb > 0 else "N/A")
            lines.append(f"• [{info.role}] {info.name}: {info.status} ({vram}, latency: {lat})")
        return "\n".join(lines)


_HEALTH_TRACKER_INSTANCE: Optional[ModelHealthTracker] = None
_TRACKER_LOCK = threading.Lock()


def get_model_health_tracker() -> ModelHealthTracker:
    """Singleton getter for ModelHealthTracker."""
    global _HEALTH_TRACKER_INSTANCE
    with _TRACKER_LOCK:
        if _HEALTH_TRACKER_INSTANCE is None:
            _HEALTH_TRACKER_INSTANCE = ModelHealthTracker()
        return _HEALTH_TRACKER_INSTANCE
