"""Screen Vision & Visual Analysis for J.A.R.V.I.S.

Provides on-demand screen capture, image compression/resizing to bound memory,
and multimodal vision inference via local Ollama models with safe fallbacks.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from config import SETTINGS
from gui_controller import ActionResult

logger = logging.getLogger("jarvis.vision")


class ScreenAnalyzer:
    """Captures and analyzes desktop visuals using local multimodal vision models."""

    def __init__(
        self,
        ollama_url: Optional[str] = None,
        vision_model: Optional[str] = None,
        log_callback: Any = None,
    ) -> None:
        self.ollama_url = (ollama_url or getattr(SETTINGS, "ollama_url", "http://127.0.0.1:11434")).rstrip("/")
        self.vision_model = vision_model or getattr(SETTINGS, "vision_model", "llava:latest")
        self.log = log_callback or (lambda _: None)

    def capture_screen_bytes(self, max_dim: int = 1024, quality: int = 85) -> Optional[bytes]:
        """Capture the primary display, resize if necessary, and encode to JPEG bytes."""
        try:
            from PIL import Image, ImageGrab  # type: ignore

            screenshot = ImageGrab.grab()
            # Bound image dimensions to conserve GPU VRAM and keep latency low
            if screenshot.width > max_dim or screenshot.height > max_dim:
                screenshot.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            screenshot.convert("RGB").save(buf, format="JPEG", quality=quality)
            return buf.getvalue()
        except Exception as exc:
            logger.error(f"Failed to capture screen: {exc}")
            self.log(f"Screen capture error: {exc}")
            return None

    def analyze_screen(
        self,
        prompt: str = "Describe what is currently visible on this computer screen, including any open applications, windows, or error messages.",
        save_path: Optional[str] = None,
    ) -> ActionResult:
        """Capture screen and run multimodal analysis."""
        img_bytes = self.capture_screen_bytes()
        if not img_bytes:
            return ActionResult(False, "Failed to capture screen image.", data={})

        if save_path:
            try:
                p = Path(save_path)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(img_bytes)
            except Exception as e:
                logger.warning(f"Could not save debug screenshot to {save_path}: {e}")

        b64_image = base64.b64encode(img_bytes).decode("utf-8")
        payload = {
            "model": self.vision_model,
            "prompt": prompt,
            "images": [b64_image],
            "stream": False,
        }

        try:
            req = urllib.request.Request(
                f"{self.ollama_url}/api/generate",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                description = data.get("response", "").strip()

            if description:
                msg = f"Visual Screen Analysis ({self.vision_model}):\n{description}"
                self.log("Screen analysis complete.")
                return ActionResult(True, msg, data={"model": self.vision_model, "description": description})
            else:
                return ActionResult(False, "Vision model returned empty response.", data={})

        except Exception as exc:
            msg = f"Vision inference unavailable ({exc}). Ensure vision model '{self.vision_model}' is installed in Ollama."
            logger.warning(msg)
            return ActionResult(False, msg, data={"error": str(exc), "model": self.vision_model})


_GLOBAL_SCREEN_ANALYZER: Optional[ScreenAnalyzer] = None


def get_screen_analyzer() -> ScreenAnalyzer:
    """Return singleton ScreenAnalyzer instance."""
    global _GLOBAL_SCREEN_ANALYZER
    if _GLOBAL_SCREEN_ANALYZER is None:
        _GLOBAL_SCREEN_ANALYZER = ScreenAnalyzer()
    return _GLOBAL_SCREEN_ANALYZER
