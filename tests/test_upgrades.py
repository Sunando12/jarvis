"""Comprehensive test suite for J.A.R.V.I.S. upgrades.

Tests structured tool schemas, two-tier model routing, context-aware modes,
rotating file logging, and safety confirmation guards.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from logging_setup import setup_logging, get_logger, HUDLogHandler
from modes import ModeManager, ModeType
from router.model_router import TwoTierModelRouter
from tools.registry import ToolRegistry, get_tool_registry
from tools.schemas import (
    AdjustVolumeArgs,
    ClickUIElementArgs,
    OpenAppArgs,
    OpenWebsiteArgs,
    SearchWebArgs,
)


class TestStructuredTools(unittest.TestCase):
    """Verify Pydantic schema validation and high-impact safety classification."""

    def setUp(self) -> None:
        self.registry = get_tool_registry()

    def test_open_app_validation(self) -> None:
        valid, data, err = self.registry.validate_tool_call("open_application", {"name": "notepad"})
        self.assertTrue(valid)
        self.assertEqual(data["name"], "notepad")
        self.assertIsNone(err)

    def test_open_app_missing_field_fails(self) -> None:
        valid, data, err = self.registry.validate_tool_call("open_application", {})
        self.assertFalse(valid)
        self.assertIn("Field required", str(err))

    def test_adjust_volume_bounds(self) -> None:
        valid, data, err = self.registry.validate_tool_call("adjust_system_volume", {"delta_percent": 15})
        self.assertTrue(valid)
        self.assertEqual(data["delta_percent"], 15)

        # Out of bounds (> 100)
        invalid, _, val_err = self.registry.validate_tool_call("adjust_system_volume", {"delta_percent": 150})
        self.assertFalse(invalid)
        self.assertIn("less than or equal to 100", str(val_err))

    def test_click_ui_element_validation(self) -> None:
        valid, data, _ = self.registry.validate_tool_call("click_ui_element", {"x": 500, "y": 300, "clicks": 2})
        self.assertTrue(valid)
        self.assertEqual(data["x"], 500)
        self.assertEqual(data["clicks"], 2)

        # Negative coordinate fails
        invalid, _, _ = self.registry.validate_tool_call("click_ui_element", {"x": -10, "y": 300})
        self.assertFalse(invalid)

    def test_high_impact_tool_identification(self) -> None:
        self.assertTrue(self.registry.is_high_impact("close_window"))
        self.assertTrue(self.registry.is_high_impact("delete_focused_item"))
        self.assertTrue(self.registry.is_high_impact("submit_focused_form"))
        self.assertTrue(self.registry.is_high_impact("run_script"))
        self.assertFalse(self.registry.is_high_impact("open_application"))
        self.assertFalse(self.registry.is_high_impact("search_web_in_browser"))


class TestTwoTierModelRouter(unittest.TestCase):
    """Verify fast vs heavy model tier selection and dynamic fallback."""

    def setUp(self) -> None:
        self.router = TwoTierModelRouter(
            fast_model="qwen2.5-coder:7b",
            heavy_model="qwen3.8-27b-64k:latest",
        )

    def test_quick_command_uses_fast_tier(self) -> None:
        tier = self.router.select_tier("open chrome browser", mode="default")
        self.assertEqual(tier, "fast")

    def test_coding_query_uses_heavy_tier(self) -> None:
        queries = [
            "debug this python script",
            "write a function to parse json",
            "fix the syntax error traceback",
            "refactor this class algorithm",
        ]
        for q in queries:
            tier = self.router.select_tier(q, mode="default")
            self.assertEqual(tier, "heavy", f"Failed for query: {q}")

    def test_coding_mode_forces_heavy_tier(self) -> None:
        tier = self.router.select_tier("hello jarvis", mode="coding")
        self.assertEqual(tier, "heavy")

    def test_resolve_model_with_installed_list(self) -> None:
        installed = ["qwen2.5-coder:7b", "qwen3.8-27b-64k:latest"]
        resolved_fast = self.router.resolve_model("fast", installed_models=installed)
        resolved_heavy = self.router.resolve_model("heavy", installed_models=installed)
        self.assertEqual(resolved_fast, "qwen2.5-coder:7b")
        self.assertEqual(resolved_heavy, "qwen3.8-27b-64k:latest")

    def test_resolve_model_falls_back_when_missing(self) -> None:
        # If heavy_model is not in installed list, fall back to best available candidate
        installed = ["qwen2.5-coder:7b", "qwen3-coder:latest"]
        resolved = self.router.resolve_model("heavy", installed_models=installed)
        self.assertIn(resolved, installed)


class TestContextModes(unittest.TestCase):
    """Verify mode switching and tool access controls."""

    def setUp(self) -> None:
        self.manager = ModeManager(initial_mode="default")

    def test_default_mode(self) -> None:
        self.assertEqual(self.manager.current_mode, "default")
        self.assertTrue(self.manager.is_tool_allowed("open_application"))
        self.assertTrue(self.manager.is_tool_allowed("type_in_focused_app"))

    def test_switch_mode(self) -> None:
        self.assertTrue(self.manager.set_mode("coding"))
        self.assertEqual(self.manager.current_mode, "coding")
        self.assertEqual(self.manager.get_config().preferred_tier, "heavy")

    def test_invalid_mode_rejected(self) -> None:
        self.assertFalse(self.manager.set_mode("super_saiyan"))
        self.assertEqual(self.manager.current_mode, "default")

    def test_hardware_mode_restricts_tools(self) -> None:
        self.manager.set_mode("hardware")
        self.assertTrue(self.manager.is_tool_allowed("inspect_active_ui"))
        self.assertTrue(self.manager.is_tool_allowed("arrange_windows"))
        # Arbitrary web search is restricted in hardware-only mode
        self.assertFalse(self.manager.is_tool_allowed("search_web_in_browser"))


class TestRotatingLogging(unittest.TestCase):
    """Verify rotating log creation and HUD handler mirroring."""

    def test_setup_logging_creates_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "test_jarvis.log"
            hud_messages: list[str] = []

            logger = setup_logging(
                log_file=log_path,
                hud_callback=lambda m: hud_messages.append(m),
            )
            logger.info("Test log record for J.A.R.V.I.S.")

            self.assertTrue(log_path.exists())
            content = log_path.read_text(encoding="utf-8")
            self.assertIn("Test log record for J.A.R.V.I.S.", content)
            self.assertTrue(any("Test log record for J.A.R.V.I.S." in m for m in hud_messages))

            # Close and remove handlers so Windows releases the file lock before tmp_dir cleanup
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)


if __name__ == "__main__":
    unittest.main()
