"""Unit tests for J.A.R.V.I.S. Startup Salute and Morning/Session Briefing Engine."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from config import SETTINGS
from intent_router import IntentRouter


class TestBriefingRouting(unittest.TestCase):
    """Test voice and text intent routing for briefing commands."""

    def setUp(self) -> None:
        self.router = IntentRouter()

    def test_morning_briefing_route(self) -> None:
        res = self.router.route("give me a morning briefing")
        self.assertEqual(res.name, "session_briefing")

    def test_session_briefing_route(self) -> None:
        res = self.router.route("session briefing")
        self.assertEqual(res.name, "session_briefing")

    def test_brief_me_route(self) -> None:
        res = self.router.route("brief me")
        self.assertEqual(res.name, "session_briefing")

    def test_status_briefing_route(self) -> None:
        res = self.router.route("status briefing")
        self.assertEqual(res.name, "session_briefing")


class TestSessionBriefingGeneration(unittest.TestCase):
    """Test content synthesis in session briefing."""

    def test_briefing_text_components(self) -> None:
        from main import Jarvis
        with patch.object(Jarvis, "_install_hotkeys"), \
             patch("audio_io.AudioIO.speak"):
            mock_hud = MagicMock()
            jarvis = Jarvis(hud=mock_hud)

            briefing = jarvis.session_briefing()

            # Should contain a time greeting, mode, and sandbox info
            self.assertTrue(any(g in briefing for g in ["Good morning", "Good afternoon", "Good evening"]))
            self.assertIn("Operating in", briefing)
            jarvis.shutdown()
            self.assertIn("mode", briefing.lower())
            self.assertIn("sandbox", briefing.lower())
            jarvis.audio.speak.assert_called_once()
            jarvis.hud.post_timeline.assert_called_once()
            if hasattr(jarvis, "hud") and hasattr(jarvis.hud, "root"):
                try:
                    jarvis.hud.root.destroy()
                except Exception:
                    pass


if __name__ == "__main__":
    unittest.main()
