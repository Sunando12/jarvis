"""Unit and integration tests for clipboard tools and startup salute."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from config import SETTINGS
from gui_controller import GUIController
from intent_router import IntentRouter
from main import Jarvis


class TestProductivityAndSalute(unittest.TestCase):
    def setUp(self) -> None:
        self.gui = GUIController()
        self.router = IntentRouter()

    def test_clipboard_set_and_get(self) -> None:
        test_str = "JARVIS_TEST_CLIPBOARD_STRING_12345"
        set_res = self.gui.set_clipboard_text(test_str)
        self.assertTrue(set_res.ok)

        get_res = self.gui.get_clipboard_text()
        self.assertTrue(get_res.ok)
        self.assertEqual(get_res.data.get("text"), test_str)

    def test_clipboard_routing(self) -> None:
        for prompt in ["what is on my clipboard", "read clipboard", "check clipboard", "clipboard content"]:
            intent = self.router.route(prompt)
            self.assertEqual(intent.name, "get_clipboard_text", f"Failed on prompt: {prompt}")
            self.assertEqual(intent.tool, "get_clipboard_text")

        copy_intent = self.router.route("copy to clipboard deployment ready")
        self.assertEqual(copy_intent.name, "set_clipboard_text")
        self.assertEqual(copy_intent.tool, "set_clipboard_text")
        self.assertEqual(copy_intent.arguments.get("text"), "deployment ready")

    def test_startup_salute_time_aware(self) -> None:
        with patch.object(Jarvis, "__init__", lambda self: None):
            jarvis = Jarvis()
            jarvis.logger = MagicMock()
            jarvis.hud = MagicMock()
            jarvis.audio = MagicMock()

            jarvis.trigger_startup_salute()
            self.assertTrue(getattr(jarvis, "_salute_fired", False))
            jarvis.audio.speak.assert_called_once()
            call_text = jarvis.audio.speak.call_args[0][0]
            self.assertIn("Boss. J.A.R.V.I.S. is online", call_text)
            self.assertTrue(any(g in call_text for g in ["Good morning", "Good afternoon", "Good evening"]))

            # Duplicate salute guard
            jarvis.trigger_startup_salute()
            self.assertEqual(jarvis.audio.speak.call_count, 1)


if __name__ == "__main__":
    unittest.main()
