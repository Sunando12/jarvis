"""Unit tests for hardcoded Spotify song play routing and execution."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from gui_controller import GUIController
from intent_router import IntentRouter
from tools.registry import get_tool_registry
from tools.schemas import PlaySpotifySongArgs


class TestSpotifyRouting(unittest.TestCase):
    def setUp(self) -> None:
        self.router = IntentRouter()

    def test_play_song_direct(self) -> None:
        intent = self.router.route("play Bohemian Rhapsody")
        self.assertEqual(intent.name, "play_spotify_song")
        self.assertEqual(intent.tool, "play_spotify_song")
        self.assertIsNotNone(intent.arguments)
        self.assertEqual(intent.arguments["song_name"], "Bohemian Rhapsody")

    def test_play_song_on_spotify(self) -> None:
        intent = self.router.route("play Starboy on Spotify")
        self.assertEqual(intent.name, "play_spotify_song")
        self.assertEqual(intent.tool, "play_spotify_song")
        self.assertIsNotNone(intent.arguments)
        self.assertEqual(intent.arguments["song_name"], "Starboy")

    def test_search_and_play_song(self) -> None:
        intent = self.router.route("search and play mockingbird")
        self.assertEqual(intent.name, "play_spotify_song")
        self.assertEqual(intent.tool, "play_spotify_song")
        self.assertIsNotNone(intent.arguments)
        self.assertEqual(intent.arguments["song_name"], "mockingbird")

    def test_put_on_song(self) -> None:
        intent = self.router.route("put on Shape of You")
        self.assertEqual(intent.name, "play_spotify_song")
        self.assertEqual(intent.tool, "play_spotify_song")
        self.assertIsNotNone(intent.arguments)
        self.assertEqual(intent.arguments["song_name"], "Shape of You")

    def test_listen_to_song(self) -> None:
        intent = self.router.route("listen to Hotel California")
        self.assertEqual(intent.name, "play_spotify_song")
        self.assertEqual(intent.tool, "play_spotify_song")
        self.assertIsNotNone(intent.arguments)
        self.assertEqual(intent.arguments["song_name"], "Hotel California")

    def test_play_the_song_prefix(self) -> None:
        intent = self.router.route("play the song Lose Yourself")
        self.assertEqual(intent.name, "play_spotify_song")
        self.assertIsNotNone(intent.arguments)
        self.assertEqual(intent.arguments["song_name"], "Lose Yourself")

    def test_generic_media_play_fallback(self) -> None:
        for phrase in ("play", "play music", "play song", "resume", "unpause"):
            intent = self.router.route(phrase)
            self.assertEqual(intent.name, "media_control", f"Failed for {phrase}")
            self.assertEqual(intent.tool, "media_control")
            self.assertEqual(intent.arguments, {"action": "play_pause"})

    def test_generic_media_pause_and_skip(self) -> None:
        intent_pause = self.router.route("pause music")
        self.assertEqual(intent_pause.name, "media_control")
        self.assertEqual(intent_pause.arguments, {"action": "play_pause"})

        intent_next = self.router.route("next song")
        self.assertEqual(intent_next.name, "media_control")
        self.assertEqual(intent_next.arguments, {"action": "next"})

        intent_prev = self.router.route("previous track")
        self.assertEqual(intent_prev.name, "media_control")
        self.assertEqual(intent_prev.arguments, {"action": "previous"})

    def test_spotify_search_explicit(self) -> None:
        intent = self.router.route("search spotify for synthwave")
        self.assertEqual(intent.name, "open_spotify_search")
        self.assertEqual(intent.tool, "open_spotify_search")
        self.assertEqual(intent.arguments, {"query": "synthwave"})


class TestSpotifyToolExecution(unittest.TestCase):
    def setUp(self) -> None:
        self.gui = GUIController()

    def test_schema_validation(self) -> None:
        registry = get_tool_registry()
        valid, args, err = registry.validate_tool_call(
            "play_spotify_song",
            {"song_name": "Comfortably Numb", "artist": "Pink Floyd"},
        )
        self.assertTrue(valid)
        self.assertEqual(args["song_name"], "Comfortably Numb")
        self.assertEqual(args["artist"], "Pink Floyd")

    def test_empty_song_name_fails(self) -> None:
        res = self.gui.play_spotify_song("")
        self.assertFalse(res.ok)
        self.assertIn("cannot be empty", res.message)

    @patch("time.sleep", return_value=None)
    @patch("ctypes.windll.shell32.ShellExecuteW", return_value=42)
    @patch("ctypes.windll.user32.keybd_event", return_value=1)
    def test_play_spotify_song_desktop_success(
        self,
        mock_keybd: MagicMock,
        mock_shell: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        res = self.gui.play_spotify_song("Starboy", artist="The Weeknd")
        self.assertTrue(res.ok)
        self.assertIn("Playing 'Starboy The Weeknd' on Spotify", res.message)
        self.assertEqual(res.data.get("song"), "Starboy")
        mock_shell.assert_called_once()
        self.assertGreater(mock_keybd.call_count, 0)

    @patch("time.sleep", return_value=None)
    @patch("ctypes.windll.shell32.ShellExecuteW", side_effect=Exception("Failed"))
    @patch("os.startfile", side_effect=Exception("Failed"))
    @patch("webbrowser.open", return_value=True)
    def test_play_spotify_song_web_fallback(
        self,
        mock_web: MagicMock,
        mock_startfile: MagicMock,
        mock_shell: MagicMock,
        mock_sleep: MagicMock,
    ) -> None:
        res = self.gui.play_spotify_song("Blinding Lights")
        self.assertTrue(res.ok)
        self.assertIn("web player", res.message)
        mock_web.assert_called_once()


if __name__ == "__main__":
    unittest.main()
