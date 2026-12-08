"""Unit tests for Quick Macros, Routines and Scheduled Timers."""
from __future__ import annotations

import time
import unittest
from unittest.mock import MagicMock

from core.macro_engine import MacroEngine, MACRO_ENGINE
from gui_controller import GUIController
from intent_router import IntentRouter


class TestMacroEngineCore(unittest.TestCase):
    """Test macro registration, lookup, and timer execution."""

    def setUp(self) -> None:
        self.engine = MacroEngine()

    def test_default_macros_registered(self) -> None:
        macros = self.engine.list_macros()
        self.assertIn("dev", macros)
        self.assertIn("focus", macros)
        self.assertIn("syscheck", macros)
        self.assertIn("clean", macros)

    def test_custom_macro_registration(self) -> None:
        self.engine.register("custom", "Test custom macro", [("test_tool", {"arg": 1})])
        macro = self.engine.get_macro("custom")
        self.assertIsNotNone(macro)
        self.assertEqual(len(macro.steps), 1)
        self.assertEqual(macro.steps[0].action, "test_tool")

    def test_schedule_timer_fires(self) -> None:
        callback = MagicMock()
        timer = self.engine.schedule_timer(0.05, "tea_timer", callback)
        time.sleep(0.12)
        callback.assert_called_once_with("tea_timer")

    def test_cancel_all_timers(self) -> None:
        callback = MagicMock()
        self.engine.schedule_timer(1.0, "long_timer", callback)
        self.engine.cancel_all_timers()
        time.sleep(0.1)
        callback.assert_not_called()


class TestMacroControllerAndRouter(unittest.TestCase):
    """Test GUIController macro execution and intent routing."""

    def test_run_macro_execution(self) -> None:
        gui = GUIController()
        gui.execute = MagicMock(return_value=gui._result(True, "Step ok"))
        res = gui.run_macro("focus")
        self.assertTrue(res.ok)
        self.assertIn("steps completed", res.message)

    def test_run_macro_not_found(self) -> None:
        gui = GUIController()
        res = gui.run_macro("nonexistent_macro_xyz")
        self.assertFalse(res.ok)
        self.assertIn("not found", res.message)

    def test_router_detects_run_macro(self) -> None:
        router = IntentRouter()
        res = router.route("run macro dev")
        self.assertEqual(res.name, "run_macro")
        self.assertEqual(res.tool, "run_macro")
        self.assertEqual(res.arguments.get("macro_name"), "dev")

    def test_router_detects_execute_macro(self) -> None:
        router = IntentRouter()
        res = router.route("execute macro focus")
        self.assertEqual(res.name, "run_macro")
        self.assertEqual(res.arguments.get("macro_name"), "focus")


if __name__ == "__main__":
    unittest.main()
