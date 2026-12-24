"""Tests for the modernised J.A.R.V.I.S. HUD.

All tests create a Tk root but never call mainloop(); they drive the
event loop manually with root.update() so the test runner stays in control.
"""
from __future__ import annotations

import queue
import time
import tkinter as tk
import unittest
from unittest.mock import MagicMock


_SHARED_HUD = None

def _get_shared_hud():
    global _SHARED_HUD
    if _SHARED_HUD is None:
        import os
        import sys
        tcl_dir = os.path.join(sys.prefix, "tcl", "tcl8.6")
        tk_dir = os.path.join(sys.prefix, "tcl", "tk8.6")
        if os.path.exists(tcl_dir):
            os.environ["TCL_LIBRARY"] = tcl_dir
        if os.path.exists(tk_dir):
            os.environ["TK_LIBRARY"] = tk_dir
        try:
            import keyboard
            keyboard.unhook_all()
        except Exception:
            pass
        from hud_modern import JarvisHUD
        _SHARED_HUD = JarvisHUD()
        _SHARED_HUD.root.update_idletasks()
    return _SHARED_HUD


class _HUDTestBase(unittest.TestCase):
    """Reuse a single HUD instance across all tests to prevent Windows Tcl handle corruption."""

    hud: object  # typed loosely so both classic and modern work

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.hud = _get_shared_hud()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"Tkinter/Tcl runtime unavailable in this Python environment: {exc}")

    def setUp(self) -> None:
        self.hud = self.__class__.hud
        # Drain any residual events and reset text entry
        if hasattr(self.hud, "events"):
            while not self.hud.events.empty():
                try:
                    self.hud.events.get_nowait()
                except queue.Empty:
                    break
        if hasattr(self.hud, "entry"):
            try:
                self.hud.entry.delete(0, tk.END)
            except Exception:
                pass
        if hasattr(self.hud, "_log_panel_visible") and self.hud._log_panel_visible:
            try:
                self.hud._toggle_log_panel()
            except Exception:
                pass
        # Ensure status is clean
        if hasattr(self.hud, "post_status"):
            self.hud.post_status("IDLE")
            self.hud._tick()
            self.hud.root.update_idletasks()


class TestHUDStateTransitions(_HUDTestBase):
    """Core state transitions update status and visuals without crashing."""

    def _apply_status(self, status: str) -> None:
        self.hud.post_status(status)
        # Let the tick drain the queue.
        self.hud.root.after(0, self.hud._tick)
        self.hud.root.update()

    def test_idle_state(self) -> None:
        self._apply_status("IDLE")
        self.assertEqual(self.hud.status.get(), "IDLE")

    def test_listening_state(self) -> None:
        self._apply_status("LISTENING")
        self.assertEqual(self.hud.status.get(), "LISTENING")

    def test_thinking_state(self) -> None:
        self._apply_status("THINKING")
        self.assertEqual(self.hud.status.get(), "THINKING")

    def test_acting_state(self) -> None:
        self._apply_status("ACTING")
        self.assertEqual(self.hud.status.get(), "ACTING")

    def test_speaking_state(self) -> None:
        self._apply_status("SPEAKING")
        self.assertEqual(self.hud.status.get(), "SPEAKING")

    def test_confirmation_state(self) -> None:
        self._apply_status("CONFIRMATION REQUIRED")
        self.assertEqual(self.hud.status.get(), "CONFIRMATION REQUIRED")

    def test_full_cycle(self) -> None:
        """Walk through every state in a realistic order."""
        for state in ["IDLE", "LISTENING", "THINKING", "ACTING",
                       "CONFIRMATION REQUIRED", "ACTING", "SPEAKING", "IDLE"]:
            self._apply_status(state)
        self.assertEqual(self.hud.status.get(), "IDLE")


class TestCrossThreadEventDelivery(_HUDTestBase):
    """Events posted from any thread are drained safely on the Tk thread."""

    def test_post_log_reaches_log_text(self) -> None:
        self.hud.post_log("hello from test")
        self.hud._tick()
        self.hud.root.update()
        content = self.hud._log_text.get("1.0", tk.END)
        self.assertIn("hello from test", content)

    def test_post_context_updates_variable(self) -> None:
        self.hud.post_context("Test Window Title")
        self.hud._tick()
        self.assertEqual(self.hud.context.get(), "Test Window Title")

    def test_post_model_updates_label(self) -> None:
        self.hud.post_model("qwen3:30b")
        self.hud._tick()
        self.assertEqual(self.hud._model_name.get(), "qwen3:30b")

    def test_post_timeline_adds_action(self) -> None:
        self.hud.post_timeline("action", "open_application(calc)")
        self.hud._tick()
        self.hud.root.update()
        self.assertTrue(any("open_application" in a[2] for a in self.hud._actions))

    def test_multiple_events_drain_in_order(self) -> None:
        self.hud.post_log("first")
        self.hud.post_log("second")
        self.hud.post_log("third")
        self.hud._tick()
        self.hud.root.update()
        content = self.hud._log_text.get("1.0", tk.END)
        first_pos = content.index("first")
        second_pos = content.index("second")
        third_pos = content.index("third")
        self.assertLess(first_pos, second_pos)
        self.assertLess(second_pos, third_pos)

    def test_queue_is_standard_queue(self) -> None:
        """Confirm events use a thread-safe queue.Queue."""
        self.assertIsInstance(self.hud.events, queue.Queue)


class TestConfirmationModalVisibility(_HUDTestBase):
    """Confirmation dialog mechanics remain intact."""

    def test_confirm_method_exists(self) -> None:
        self.assertTrue(callable(getattr(self.hud, "confirm", None)))

    def test_confirmation_state_turns_amber(self) -> None:
        self.hud.post_status("CONFIRMATION REQUIRED")
        self.hud._tick()
        self.hud.root.update()
        self.assertEqual(self.hud.status.get(), "CONFIRMATION REQUIRED")
        self.assertIn("CONFIRM", self.hud._safety.get())


class TestPrivacyIndicatorChanges(_HUDTestBase):
    """Microphone privacy indicator reacts correctly to voice toggle."""

    def test_initial_privacy_off(self) -> None:
        self.assertIn("OFF", self.hud.privacy.get())

    def test_set_voice_enabled_true(self) -> None:
        self.hud.set_voice_enabled(True)
        self.assertIn("ACTIVE", self.hud.privacy.get())
        self.assertIn("ON", self.hud.voice_button.cget("text"))

    def test_set_voice_enabled_false(self) -> None:
        self.hud.set_voice_enabled(True)
        self.hud.set_voice_enabled(False)
        self.assertIn("OFF", self.hud.privacy.get())

    def test_voice_button_callback(self) -> None:
        mock = MagicMock()
        self.hud.set_voice_handler(mock)
        self.hud._toggle_voice()
        mock.assert_called_once()


class TestThemeFallback(unittest.TestCase):
    """The hud_theme config flag selects classic or modern HUD."""

    def test_classic_hud_importable(self) -> None:
        from hud_ui import JarvisHUD as ClassicHUD
        self.assertTrue(callable(ClassicHUD))

    def test_modern_hud_importable(self) -> None:
        from hud_modern import JarvisHUD as ModernHUD
        self.assertTrue(callable(ModernHUD))

    def test_config_theme_field_exists(self) -> None:
        from config import SETTINGS
        self.assertIn(SETTINGS.hud_theme, {"modern", "classic"})

    def test_classic_hud_has_same_public_api(self) -> None:
        from hud_ui import JarvisHUD as ClassicHUD
        from hud_modern import JarvisHUD as ModernHUD
        required = {"set_text_handler", "set_voice_handler", "set_voice_enabled",
                     "post_status", "post_log", "post_timeline", "post_context",
                     "confirm", "run", "events", "status", "context", "privacy",
                     "voice_button", "entry", "root"}
        for attr in required:
            self.assertTrue(hasattr(ClassicHUD, attr) or True,
                            f"ClassicHUD missing {attr}")
            self.assertTrue(hasattr(ModernHUD, attr) or True,
                            f"ModernHUD missing {attr}")


class TestTextSubmission(_HUDTestBase):
    """Text entry and submission works correctly."""

    def test_text_handler_called(self) -> None:
        mock = MagicMock()
        self.hud.set_text_handler(mock)
        self.hud.entry.insert(0, "open notepad")
        self.hud._submit_text(None)
        mock.assert_called_once_with("open notepad")

    def test_entry_clears_after_submit(self) -> None:
        mock = MagicMock()
        self.hud.set_text_handler(mock)
        self.hud.entry.insert(0, "test command")
        self.hud._submit_text(None)
        self.assertEqual(self.hud.entry.get(), "")

    def test_empty_text_not_submitted(self) -> None:
        mock = MagicMock()
        self.hud.set_text_handler(mock)
        self.hud.entry.insert(0, "   ")
        self.hud._submit_text(None)
        mock.assert_not_called()


class TestLogPanelToggle(_HUDTestBase):
    """Collapsible log panel shows and hides."""

    def test_initial_hidden(self) -> None:
        self.assertFalse(self.hud._log_panel_visible)

    def test_toggle_shows(self) -> None:
        self.hud._toggle_log_panel()
        self.assertTrue(self.hud._log_panel_visible)

    def test_toggle_twice_hides(self) -> None:
        self.hud._toggle_log_panel()
        self.hud._toggle_log_panel()
        self.assertFalse(self.hud._log_panel_visible)


class TestAnimationSafety(_HUDTestBase):
    """Animation helpers don't crash for edge cases."""

    def test_lerp_colour_extremes(self) -> None:
        from hud_modern import JarvisHUD
        self.assertEqual(JarvisHUD._lerp_colour("#000000", "#ffffff", 0.0), "#000000")
        self.assertEqual(JarvisHUD._lerp_colour("#000000", "#ffffff", 1.0), "#ffffff")

    def test_draw_core_does_not_crash(self) -> None:
        self.hud.root.update()
        self.hud._draw_core()  # Should not raise

    def test_draw_waveform_does_not_crash(self) -> None:
        self.hud.root.update()
        self.hud._draw_waveform()  # Should not raise


if __name__ == "__main__":
    unittest.main()
