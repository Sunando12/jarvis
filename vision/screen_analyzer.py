"""Screen Vision & Visual Analysis for J.A.R.V.I.S. 2.0.

Capabilities:
- Capture primary monitor, selected monitor (via Win32 EnumDisplayMonitors), or selected window
- Privacy guard blocking sensitive windows + optional explicit consent gate
- Screen-change detection (normalized pixel diff)
- Windows UI Automation (UIA) control enumeration (distinct from visual inference)
- Local Ollama vision-model auto-detection and multimodal Q&A (never silently uploads to cloud)
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import io
import json
import logging
import re
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from config import SETTINGS
from core.contracts import ActionResult

logger = logging.getLogger("jarvis.vision")

_SENSITIVE_WINDOW_RE = re.compile(
    r"\b(1password|bitwarden|keepass|lastpass|incognito|inprivate|private browsing|password|bank|wallet|seed phrase)\b",
    re.IGNORECASE,
)

_VISION_MODEL_HINTS = ("llava", "vision", "vl", "moondream", "minicpm-v", "bakllava", "qwen2.5vl", "qwen3-vl")


class ScreenAnalyzer:
    """Captures and analyzes desktop visuals with privacy controls and monitor/window targeting."""

    def __init__(
        self,
        ollama_url: Optional[str] = None,
        vision_model: Optional[str] = None,
        log_callback: Any = None,
        privacy_mode: bool = True,
        confirm_cb: Optional[Callable[[str], bool]] = None,
        require_consent: bool = False,
    ) -> None:
        self.ollama_url = (ollama_url or getattr(SETTINGS, "ollama_url", "http://127.0.0.1:11434")).rstrip("/")
        self.vision_model = vision_model or getattr(SETTINGS, "vision_model", "llava:latest")
        self.log = log_callback or (lambda _: None)
        self.privacy_mode = bool(privacy_mode)
        self.confirm_cb = confirm_cb
        self.require_consent = bool(require_consent)
        self.recording_enabled = False
        self._last_frame_hash: Optional[str] = None
        self._last_frame_bytes: Optional[bytes] = None

    def set_privacy_mode(self, enabled: bool) -> None:
        self.privacy_mode = bool(enabled)
        self.log(f"Vision privacy mode set to {'ON' if self.privacy_mode else 'OFF'}.")

    def is_capture_allowed(self, active_window_title: Optional[str] = None) -> Tuple[bool, str]:
        """Block screen capture when sensitive applications are in the foreground."""
        if not self.privacy_mode:
            return True, "Privacy mode OFF"
        title = active_window_title
        if title is None:
            try:
                import pygetwindow as gw  # type: ignore
                win = gw.getActiveWindow()
                title = win.title if win else ""
            except Exception:
                title = ""
        if title and _SENSITIVE_WINDOW_RE.search(title):
            return False, f"Screen capture blocked by privacy guard (sensitive window '{title}')."
        if self.require_consent and self.confirm_cb is not None:
            if not self.confirm_cb("Allow J.A.R.V.I.S. to capture and inspect the screen locally?"):
                return False, "Screen capture declined by user."
        return True, "Capture permitted"

    @staticmethod
    def list_monitors() -> List[Dict[str, int]]:
        """Enumerate connected display monitors and their virtual-screen bounding boxes."""
        monitors: List[Dict[str, int]] = []
        try:
            user32 = ctypes.windll.user32

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.POINTER(RECT), ctypes.c_double)

            def _cb(_hmon, _hdc, lprect, _lparam):
                r = lprect.contents
                monitors.append({
                    "index": len(monitors),
                    "left": int(r.left),
                    "top": int(r.top),
                    "right": int(r.right),
                    "bottom": int(r.bottom),
                    "width": int(r.right - r.left),
                    "height": int(r.bottom - r.top),
                })
                return 1

            user32.EnumDisplayMonitors(0, 0, MONITORENUMPROC(_cb), 0)
        except Exception:
            pass
        return monitors

    def detect_installed_vision_model(self) -> Optional[str]:
        """Check local Ollama /api/tags for an installed multimodal vision model."""
        try:
            with urllib.request.urlopen(f"{self.ollama_url}/api/tags", timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            names = [str(m.get("name", "")) for m in data.get("models", []) if m.get("name")]
            if self.vision_model in names:
                return self.vision_model
            for name in names:
                low = name.lower()
                if any(hint in low for hint in _VISION_MODEL_HINTS):
                    return name
            return None
        except Exception:
            return None

    @staticmethod
    def compute_frame_diff_ratio(prev_bytes: Optional[bytes], curr_bytes: bytes) -> float:
        """Compute normalized visual difference ratio (0.0 = identical, 1.0 = completely different)."""
        if not prev_bytes:
            return 1.0
        if hashlib.sha256(prev_bytes).digest() == hashlib.sha256(curr_bytes).digest():
            return 0.0
        try:
            from PIL import Image, ImageChops  # type: ignore
            img_a = Image.open(io.BytesIO(prev_bytes)).convert("L").resize((64, 64))
            img_b = Image.open(io.BytesIO(curr_bytes)).convert("L").resize((64, 64))
            diff = ImageChops.difference(img_a, img_b)
            hist = diff.histogram()
            total_pixels = 64 * 64
            mean_delta = sum(i * count for i, count in enumerate(hist)) / total_pixels
            return round(min(1.0, mean_delta / 255.0), 4)
        except Exception:
            return 1.0

    def extract_ui_context(self, img_bytes: Optional[bytes] = None, max_controls: int = 25) -> Dict[str, Any]:
        """Extract foreground window title, UI Automation controls, and optional OCR text."""
        title = "Unknown"
        controls: List[Dict[str, Any]] = []
        ocr_text = ""
        uia_error: Optional[str] = None

        try:
            import pygetwindow as gw  # type: ignore
            win = gw.getActiveWindow()
            if win and win.title:
                title = win.title
        except Exception:
            pass

        try:
            from pywinauto import Desktop  # type: ignore
            active = Desktop(backend="uia").get_active()
            if active is not None:
                if title == "Unknown":
                    title = str(active.window_text() or "Unknown")
                for ctrl in active.descendants()[:max_controls]:
                    try:
                        label = str(ctrl.window_text() or "").strip()[:80]
                        role = str(getattr(ctrl.element_info, "control_type", "") or ctrl.friendly_class_name())
                        enabled = bool(ctrl.is_enabled())
                        actions: List[str] = []
                        if enabled:
                            if role.lower() in {"button", "menuitem", "hyperlink", "checkbox", "radiobutton"}:
                                actions.append("invoke")
                            elif role.lower() in {"edit", "combobox"}:
                                actions.append("type")
                            if label or actions:
                                controls.append({"label": label, "role": role, "enabled": enabled, "actions": actions})
                    except Exception:
                        continue
        except Exception as exc:
            uia_error = str(exc)

        if img_bytes:
            try:
                import pytesseract  # type: ignore
                from PIL import Image  # type: ignore
                img = Image.open(io.BytesIO(img_bytes))
                ocr_text = pytesseract.image_to_string(img).strip()[:1500]
            except Exception:
                ocr_text = ""

        payload: Dict[str, Any] = {"window_title": title, "controls": controls, "ocr_text": ocr_text}
        if uia_error:
            payload["uia_status"] = uia_error
        return payload

    def capture_screen_bytes(
        self,
        max_dim: int = 1024,
        quality: int = 85,
        monitor_index: Optional[int] = None,
        window_title: Optional[str] = None,
        require_consent: bool = False,
        confirm_cb: Optional[Callable[[str], bool]] = None,
    ) -> Optional[bytes]:
        """Capture primary monitor, selected monitor, or selected window as resized JPEG bytes."""
        if require_consent:
            if confirm_cb is None or not confirm_cb("Allow J.A.R.V.I.S. to capture a screenshot of your screen?"):
                self.log("Screen capture blocked: explicit user consent was not granted.")
                return None
        allowed, reason = self.is_capture_allowed(active_window_title=window_title)
        if not allowed:
            self.log(reason)
            return None
        try:
            from PIL import Image, ImageGrab  # type: ignore

            bbox: Optional[Tuple[int, int, int, int]] = None
            all_screens = False

            if window_title:
                import pygetwindow as gw  # type: ignore
                matches = [w for w in gw.getAllWindows() if window_title.lower() in (w.title or "").lower()]
                if not matches:
                    self.log(f"No window matching '{window_title}' found.")
                    return None
                win = matches[0]
                if win.isMinimized:
                    win.restore()
                bbox = (int(win.left), int(win.top), int(win.right), int(win.bottom))
                all_screens = True
            elif monitor_index is not None:
                mons = self.list_monitors()
                if 0 <= monitor_index < len(mons):
                    m = mons[monitor_index]
                    bbox = (m["left"], m["top"], m["right"], m["bottom"])
                    all_screens = True

            screenshot = ImageGrab.grab(bbox=bbox, all_screens=all_screens)
            if screenshot.width > max_dim or screenshot.height > max_dim:
                screenshot.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            screenshot.convert("RGB").save(buf, format="JPEG", quality=quality)
            return buf.getvalue()
        except Exception as exc:
            logger.error(f"Failed to capture screen: {exc}")
            self.log(f"Screen capture error: {exc}")
            return None

    def capture_screenshot(
        self,
        save_path: Optional[str] = None,
        monitor_index: Optional[int] = None,
        window_title: Optional[str] = None,
        require_consent: bool = False,
        confirm_cb: Optional[Callable[[str], bool]] = None,
    ) -> ActionResult:
        """Capture a screenshot (primary, monitor, or window) and optionally save to disk."""
        if require_consent and (confirm_cb is None or not confirm_cb("Allow J.A.R.V.I.S. to capture a screenshot of your screen?")):
            return ActionResult(False, "Screen capture declined: explicit user consent is required.", data={"privacy_blocked": True})
        if monitor_index is not None:
            mons = self.list_monitors()
            if monitor_index < 0 or monitor_index >= len(mons):
                return ActionResult(False, f"Monitor index {monitor_index} is out of range (available: 0..{max(0, len(mons) - 1)}).", data={})
        img_bytes = self.capture_screen_bytes(
            monitor_index=monitor_index,
            window_title=window_title,
            require_consent=False,
        )
        if not img_bytes:
            return ActionResult(False, "Failed to capture screenshot (blocked by privacy guard or display error).", data={})
        target_path = Path(save_path) if save_path else (Path("outputs") / "screenshots" / f"capture_{hashlib.md5(img_bytes).hexdigest()[:8]}.jpg")
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(img_bytes)
        except Exception as exc:
            return ActionResult(False, f"Captured {len(img_bytes)} bytes but failed to save: {exc}", data={"bytes": len(img_bytes)})
        return ActionResult(
            True,
            f"Captured screenshot ({len(img_bytes)} bytes) saved to {target_path}.",
            data={"path": str(target_path), "bytes": len(img_bytes), "monitor_index": monitor_index, "window_title": window_title},
        )

    def analyze_screen(
        self,
        prompt: str = "Describe what is currently visible on this computer screen, including any open applications, windows, or error messages.",
        save_path: Optional[str] = None,
        monitor_index: Optional[int] = None,
        window_title: Optional[str] = None,
        require_consent: bool = False,
        confirm_cb: Optional[Callable[[str], bool]] = None,
    ) -> ActionResult:
        """Capture screen and run local multimodal vision analysis (distinct from UIA)."""
        if require_consent and (confirm_cb is None or not confirm_cb("Allow J.A.R.V.I.S. to capture and visually analyze your screen?")):
            return ActionResult(False, "Screen analysis declined: explicit user consent is required.", data={"privacy_blocked": True})
        allowed, reason = self.is_capture_allowed(active_window_title=window_title)
        if not allowed:
            return ActionResult(False, reason, data={"privacy_blocked": True})

        img_bytes = self.capture_screen_bytes(monitor_index=monitor_index, window_title=window_title)
        if not img_bytes:
            return ActionResult(False, "Failed to capture screen image.", data={})

        diff_ratio = self.compute_frame_diff_ratio(self._last_frame_bytes, img_bytes)
        self._last_frame_bytes = img_bytes
        self._last_frame_hash = hashlib.sha256(img_bytes).hexdigest()
        ui_ctx = self.extract_ui_context(img_bytes)

        if save_path:
            try:
                p = Path(save_path)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(img_bytes)
            except Exception as e:
                logger.warning(f"Could not save debug screenshot to {save_path}: {e}")

        model_to_use = self.detect_installed_vision_model() or self.vision_model
        b64_image = base64.b64encode(img_bytes).decode("utf-8")
        payload = {
            "model": model_to_use,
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
                msg = f"Visual Screen Analysis ({model_to_use}):\n{description}"
                self.log("Screen analysis complete.")
                return ActionResult(
                    True,
                    msg,
                    data={
                        "model": model_to_use,
                        "description": description,
                        "change_ratio": diff_ratio,
                        "ui_context": ui_ctx,
                        "visual_understanding": True,
                    },
                )
            return ActionResult(False, "Vision model returned empty response.", data={"ui_context": ui_ctx, "visual_understanding": False})

        except Exception as exc:
            msg = (
                f"Visual understanding unavailable ({exc}). No multimodal vision model (such as '{model_to_use}') "
                f"is installed/responding in local Ollama. Run: ollama pull llava:latest. "
                f"(UIA active window: '{ui_ctx.get('window_title', 'Unknown')}', {len(ui_ctx.get('controls', []))} UIA controls)."
            )
            logger.warning(msg)
            return ActionResult(
                False,
                msg,
                data={"error": str(exc), "model": model_to_use, "ui_context": ui_ctx, "visual_understanding": False},
            )


_GLOBAL_SCREEN_ANALYZER: Optional[ScreenAnalyzer] = None


def get_screen_analyzer() -> ScreenAnalyzer:
    """Return singleton ScreenAnalyzer instance."""
    global _GLOBAL_SCREEN_ANALYZER
    if _GLOBAL_SCREEN_ANALYZER is None:
        _GLOBAL_SCREEN_ANALYZER = ScreenAnalyzer()
    return _GLOBAL_SCREEN_ANALYZER
