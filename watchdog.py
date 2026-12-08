"""Background health watchdog and auto-recovery for J.A.R.V.I.S."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, Optional
import urllib.request

from config import SETTINGS


class AssistantWatchdog:
    """Monitors worker thread execution, local Ollama connectivity, and system limits."""

    def __init__(
        self,
        logger: Optional[logging.Logger] = None,
        on_hang_detected: Optional[Callable[[], None]] = None,
        max_processing_seconds: float = 180.0,
        check_interval_seconds: float = 5.0,
    ) -> None:
        self.logger = logger or logging.getLogger("JARVIS.Watchdog")
        self.on_hang_detected = on_hang_detected
        self.max_processing_seconds = max_processing_seconds
        self.check_interval_seconds = check_interval_seconds

        self._current_command: Optional[str] = None
        self._command_start_time: Optional[float] = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._monitor_thread: Optional[threading.Thread] = None

    def notify_start(self, command: str) -> None:
        """Record the start of a command execution."""
        with self._lock:
            self._current_command = command
            self._command_start_time = time.monotonic()

    def notify_finish(self) -> None:
        """Mark the active command as completed."""
        with self._lock:
            self._current_command = None
            self._command_start_time = None

    def is_hung(self) -> bool:
        """Check if current command has exceeded maximum processing time."""
        with self._lock:
            if self._command_start_time is None:
                return False
            elapsed = time.monotonic() - self._command_start_time
            return elapsed > self.max_processing_seconds

    def check_ollama_health(self, timeout_s: float = 2.0) -> bool:
        """Check whether local Ollama server is responding to ping."""
        endpoint = getattr(SETTINGS, "ollama_url", "http://127.0.0.1:11434").rstrip("/")
        try:
            with urllib.request.urlopen(f"{endpoint}/api/tags", timeout=timeout_s) as resp:
                return resp.status == 200
        except Exception:
            return False

    def trigger_recovery(self) -> None:
        """Trigger emergency recovery callback if a hang is detected."""
        self.logger.warning("Watchdog detected execution timeout! Initiating auto-recovery.")
        if self.on_hang_detected and callable(self.on_hang_detected):
            try:
                self.on_hang_detected()
            except Exception as exc:
                self.logger.error(f"Error during auto-recovery: {exc}")
        self.notify_finish()

    def start(self) -> None:
        """Start the background watchdog thread."""
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._stop_event.clear()
        self._monitor_thread = threading.Thread(target=self._run_loop, daemon=True, name="JarvisWatchdog")
        self._monitor_thread.start()

    def stop(self) -> None:
        """Stop the background watchdog thread."""
        self._stop_event.set()
        if self._monitor_thread:
            self._monitor_thread.join(timeout=1.0)
            self._monitor_thread = None

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if self.is_hung():
                    self.trigger_recovery()
            except Exception as exc:
                self.logger.error(f"Watchdog loop error: {exc}")
            self._stop_event.wait(self.check_interval_seconds)
