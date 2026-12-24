"""Thread-safe rotating file logging for J.A.R.V.I.S.

Ensures logs and crash diagnostics are captured even when running without a console
via `pythonw.exe` or `.vbs` launchers. Optionally mirrors messages to a HUD log callback.
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Optional

_LOGGER_INITIALIZED = False
_LOG_DIR = Path(__file__).resolve().parent / "logs"
_DEFAULT_LOG_FILE = _LOG_DIR / "jarvis.log"


class HUDLogHandler(logging.Handler):
    """Custom logging handler that delivers log messages to the HUD GUI queue."""

    def __init__(self, callback: Callable[[str], None]) -> None:
        super().__init__()
        self.callback = callback

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.callback(msg)
        except Exception:
            self.handleError(record)


def setup_logging(
    log_file: Optional[Path] = None,
    log_level: int = logging.INFO,
    hud_callback: Optional[Callable[[str], None]] = None,
) -> logging.Logger:
    """Initialize rotating file logger and optional HUD hook."""
    global _LOGGER_INITIALIZED

    target_file = log_file or _DEFAULT_LOG_FILE
    target_file.parent.mkdir(parents=True, exist_ok=True)

    root_logger = logging.getLogger("jarvis")
    root_logger.setLevel(log_level)

    # If a specific log_file is requested or not yet initialized, configure file handler
    file_handlers = [h for h in root_logger.handlers if isinstance(h, RotatingFileHandler)]
    target_str = str(target_file.resolve())
    has_target_handler = any(getattr(h, "baseFilename", None) == target_str for h in file_handlers)

    if not has_target_handler:
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        # 5 MB per file, keep up to 3 backup archives
        rotating_handler = RotatingFileHandler(
            filename=str(target_file),
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        rotating_handler.setFormatter(formatter)
        rotating_handler.setLevel(log_level)
        root_logger.addHandler(rotating_handler)

        _LOGGER_INITIALIZED = True

    if hud_callback:
        # Remove any prior HUDLogHandler to prevent duplicate log emission
        for existing in list(root_logger.handlers):
            if isinstance(existing, HUDLogHandler):
                root_logger.removeHandler(existing)
        hud_handler = HUDLogHandler(hud_callback)
        hud_formatter = logging.Formatter(fmt="[%(levelname)s] %(message)s")
        hud_handler.setFormatter(hud_formatter)
        hud_handler.setLevel(log_level)
        root_logger.addHandler(hud_handler)

    return root_logger


def get_logger(name: str = "jarvis") -> logging.Logger:
    """Return a named child logger under the jarvis namespace."""
    return logging.getLogger(name)
