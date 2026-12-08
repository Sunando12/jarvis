"""Unit and integration tests for J.A.R.V.I.S. modular plugin subsystem."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from gui_controller import GUIController
from intent_router import IntentRouter
from plugins.base import BasePlugin
from plugins.loader import PluginManager, get_plugin_manager
from plugins.productivity_plugin import ProductivityPlugin
from tools.registry import ToolRegistry


class TestPluginSubsystem(unittest.TestCase):
    def setUp(self) -> None:
        self.tool_registry = ToolRegistry()
        self.gui_controller = GUIController()
        self.intent_router = IntentRouter()
        self.plugin_manager = PluginManager(plugins_dir="plugins")

    def test_discover_and_load_builtin_plugins(self) -> None:
        count = self.plugin_manager.discover_and_load(
            self.tool_registry,
            self.gui_controller,
            self.intent_router,
        )
        self.assertGreaterEqual(count, 1)
        self.assertIn("productivity_plugin", self.plugin_manager.get_plugin_names())

        # Verify tools were registered
        self.assertTrue(self.tool_registry.is_known_tool("quick_note"))
        self.assertTrue(self.tool_registry.is_known_tool("list_notes"))
        self.assertTrue(self.tool_registry.is_known_tool("set_timer"))

    def test_productivity_plugin_notes(self) -> None:
        plugin = ProductivityPlugin()
        # Test creating a quick note
        res = plugin.quick_note("Unit test note content")
        self.assertTrue(res.ok)
        self.assertIn("Unit test note content", res.message)

        # Test listing notes
        res_list = plugin.list_notes(limit=3)
        self.assertTrue(res_list.ok)
        self.assertGreaterEqual(res_list.data.get("count", 0), 1)

    def test_productivity_plugin_timer(self) -> None:
        plugin = ProductivityPlugin()
        res = plugin.set_timer(minutes=0.01, label="TestTimer")
        self.assertTrue(res.ok)
        self.assertIn("TestTimer", res.message)

    def test_dynamic_intent_routing(self) -> None:
        self.plugin_manager.discover_and_load(
            self.tool_registry,
            self.gui_controller,
            self.intent_router,
        )
        intent = self.intent_router.route("quick note buy groceries")
        self.assertEqual(intent.name, "quick_note")
        self.assertEqual(intent.tool, "quick_note")

        intent_list = self.intent_router.route("show notes")
        self.assertEqual(intent_list.name, "list_notes")


if __name__ == "__main__":
    unittest.main()
