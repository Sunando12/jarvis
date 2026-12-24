"""Unit tests for Active Context, Spotify Search, DND, and Plugin tools."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from config import SETTINGS
from gui_controller import GUIController
from intent_router import IntentRouter
from tools.registry import get_tool_registry


class TestActiveContext(unittest.TestCase):
    """Test get_active_context tool and router."""

    def test_get_active_context_controller(self) -> None:
        gui = GUIController()
        with patch.object(gui, "inspect_active_ui", return_value=gui._result(True, "OK", title="Test Window")), \
             patch.object(gui, "get_clipboard_text", return_value=gui._result(True, "OK", text="Sample clipboard content")):
            res = gui.get_active_context()
            self.assertTrue(res.ok)
            self.assertIn("Test Window", res.data["window"])
            self.assertIn("Sample clipboard content", res.data["clipboard"])

    def test_router_active_context(self) -> None:
        router = IntentRouter()
        for phrase in ["what am i doing", "active context", "current context"]:
            res = router.route(phrase)
            self.assertEqual(res.name, "get_active_context", f"Failed for phrase: '{phrase}'")
            self.assertEqual(res.tool, "get_active_context")
        screen_res = router.route("what is on my screen")
        self.assertEqual(screen_res.name, "analyze_screen")
        self.assertEqual(screen_res.tool, "analyze_screen")


class TestSpotifyAndMedia(unittest.TestCase):
    """Test open_spotify_search and DND controls."""

    def test_spotify_search_controller(self) -> None:
        gui = GUIController()
        with patch("os.startfile") as mock_start:
            res = gui.open_spotify_search("Hans Zimmer Interstellar")
            self.assertTrue(res.ok)
            mock_start.assert_called_once()

    def test_spotify_router(self) -> None:
        router = IntentRouter()
        res = router.route("play on spotify Daft Punk")
        self.assertEqual(res.name, "open_spotify_search")
        self.assertEqual(res.tool, "open_spotify_search")
        self.assertIn("daft punk", res.arguments["query"].lower())

    def test_toggle_dnd_controller(self) -> None:
        gui = GUIController()
        res_on = gui.toggle_dnd(True)
        self.assertTrue(res_on.ok)
        self.assertTrue(res_on.data["dnd"])

        res_off = gui.toggle_dnd(False)
        self.assertTrue(res_off.ok)
        self.assertFalse(res_off.data["dnd"])

    def test_toggle_dnd_router(self) -> None:
        router = IntentRouter()
        res_enable = router.route("enable do not disturb")
        self.assertEqual(res_enable.name, "toggle_dnd")
        self.assertTrue(res_enable.arguments["enabled"])

        res_disable = router.route("turn off dnd")
        self.assertEqual(res_disable.name, "toggle_dnd")
        self.assertFalse(res_disable.arguments["enabled"])


class TestPluginToolAndHotkeys(unittest.TestCase):
    """Test list_plugins tool, schemas, and hotkey configurations."""

    def test_list_plugins_controller(self) -> None:
        gui = GUIController()
        res = gui.list_plugins()
        self.assertTrue(res.ok)
        self.assertIn("plugins", res.data)

    def test_list_plugins_router(self) -> None:
        router = IntentRouter()
        res = router.route("list plugins")
        self.assertEqual(res.name, "list_plugins")
        self.assertEqual(res.tool, "list_plugins")

    def test_tool_registry_contains_new_tools(self) -> None:
        reg = get_tool_registry()
        for tool_name in ["get_active_context", "search_knowledge_base", "run_macro", "open_spotify_search", "toggle_dnd", "list_plugins"]:
            self.assertTrue(reg.is_known_tool(tool_name), f"Tool '{tool_name}' missing from ToolRegistry")

    def test_hotkey_settings(self) -> None:
        self.assertEqual(SETTINGS.briefing_hotkey, "ctrl+alt+b")
        self.assertEqual(SETTINGS.focus_hotkey, "ctrl+alt+f")
        self.assertEqual(SETTINGS.user_title, "Sir")


if __name__ == "__main__":
    unittest.main()
