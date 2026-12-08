"""Comprehensive test suite for J.A.R.V.I.S. Actions, Tool Routing, and Execution."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from config import SETTINGS
from gui_controller import GUIController
from intent_router import IntentRouter
from llm_brain import OllamaBrain
from tools.registry import ToolRegistry, get_tool_registry
from tools.schemas import MediaControlArgs, OpenAppArgs, RunScriptArgs


class TestMediaControlActions(unittest.TestCase):
    """Test media control schemas, intent routing, and execution."""

    def setUp(self) -> None:
        self.router = IntentRouter()
        self.registry = get_tool_registry()
        self.gui = GUIController(MagicMock(), lambda _x: True)

    def test_media_schemas_validation(self) -> None:
        valid_actions = ["play_pause", "next", "previous", "stop", "volume_up", "volume_down", "mute"]
        for action in valid_actions:
            valid, args, err = self.registry.validate_tool_call("media_control", {"action": action})
            self.assertTrue(valid, f"Failed for {action}: {err}")
            self.assertEqual(args["action"], action)

        invalid, _, err = self.registry.validate_tool_call("media_control", {"action": "fast_forward"})
        self.assertFalse(invalid)
        self.assertIn("validation error", err.lower())

    def test_media_intent_routing(self) -> None:
        phrases = {
            "play music": "play_pause",
            "play song": "play_pause",
            "pause": "play_pause",
            "pause music": "play_pause",
            "resume": "play_pause",
            "next song": "next",
            "next track": "next",
            "skip track": "next",
            "previous song": "previous",
            "prev track": "previous",
            "stop music": "stop",
        }
        for phrase, expected_action in phrases.items():
            intent = self.router.route(phrase)
            self.assertEqual(intent.tool, "media_control", f"Failed tool route for {phrase}")
            self.assertEqual(intent.arguments.get("action"), expected_action, f"Wrong action for {phrase}")

    @patch("gui_controller.ctypes.windll.user32.keybd_event")
    def test_media_execution_fallback(self, mock_keybd) -> None:
        """Verify Windows virtual key execution works cleanly."""
        for action in ["play_pause", "next", "previous", "stop", "volume_up", "volume_down", "mute"]:
            result = self.gui.media_control(action)
            self.assertTrue(result.ok)
            self.assertEqual(result.data.get("action"), action)
            # Check keybd_event called down and up (2 calls per action)
            self.assertGreaterEqual(mock_keybd.call_count, 2)


class TestApplicationResolutionAndExecution(unittest.TestCase):
    """Test app name resolution, protocol URIs, and safety blocks."""

    def setUp(self) -> None:
        self.router = IntentRouter()
        self.gui = GUIController(MagicMock(), lambda _x: True)

    def test_app_intent_routing(self) -> None:
        intents = {
            "open notepad": "notepad",
            "can you open notepad": "notepad",
            "please open spotify": "spotify",
            "open spotify": "spotify",
            "open vscode": "vscode",
            "open visual studio code": "visual studio code",
            "open chrome": "chrome",
            "open calculator": "calculator",
        }
        for phrase, expected_app in intents.items():
            res = self.router.route(phrase)
            self.assertEqual(res.tool, "open_application", f"Failed for {phrase}")
            self.assertEqual(res.arguments.get("name"), expected_app, f"Wrong name for {phrase}")

    def test_blocked_applications(self) -> None:
        dangerous = ["powershell", "cmd.exe", "command prompt", "registry editor", "windows security"]
        for app in dangerous:
            res = self.gui.open_application(app)
            self.assertFalse(res.ok)
            self.assertIn("safety", res.message.lower())


class TestRunScriptTool(unittest.TestCase):
    """Test script tool execution and dry-run safety flags."""

    def setUp(self) -> None:
        self.gui = GUIController(MagicMock(), lambda _x: True)

    def test_run_script_nonexistent_file(self) -> None:
        res = self.gui.run_script("C:/nonexistent_script_12345.py")
        self.assertFalse(res.ok)
        self.assertIn("not found", res.message.lower())

    def test_run_script_dry_run(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".py", delete=False) as f:
            f.write(b"print('hello')\n")
            temp_path = f.name

        try:
            res = self.gui.run_script(temp_path, dry_run=True)
            self.assertTrue(res.ok)
            self.assertTrue(res.data.get("dry_run"))
            self.assertIn("simulation", res.message.lower())
        finally:
            Path(temp_path).unlink(missing_ok=True)


class TestMarkdownToolCallRecovery(unittest.TestCase):
    """Test parsing tool calls wrapped in markdown code fences or alternate keys."""

    def test_recovers_tool_from_markdown_block(self) -> None:
        raw_llm_output = (
            "Certainly, sir! I will open Spotify for you.\n"
            "```json\n"
            '{"name": "open_application", "arguments": {"name": "spotify"}}\n'
            "```\n"
        )
        parsed = OllamaBrain._parse_text_tool_calls(raw_llm_output)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["function"]["name"], "open_application")
        self.assertEqual(parsed[0]["function"]["arguments"]["name"], "spotify")

    def test_recovers_tool_with_alternate_keys(self) -> None:
        raw_llm_output = '{"tool": "media_control", "args": {"action": "play_pause"}}'
        parsed = OllamaBrain._parse_text_tool_calls(raw_llm_output)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["function"]["name"], "media_control")
        self.assertEqual(parsed[0]["function"]["arguments"]["action"], "play_pause")

    def test_ignores_non_allowlisted_tool_from_text(self) -> None:
        # High impact / input actions like click_ui_element should NOT be parsed from raw text
        raw_llm_output = '{"name": "click_ui_element", "arguments": {"x": 100, "y": 200}}'
        parsed = OllamaBrain._parse_text_tool_calls(raw_llm_output)
        self.assertEqual(len(parsed), 0)


class TestEndToEndExecutionPipeline(unittest.TestCase):
    """Test raw user prompt -> router -> validation -> execution."""

    def setUp(self) -> None:
        self.router = IntentRouter()
        self.registry = get_tool_registry()
        self.gui = GUIController(MagicMock(), lambda _x: True)

    def test_time_intent(self) -> None:
        intent = self.router.route("tell me the time")
        self.assertEqual(intent.name, "tell_time")

    def test_media_pipeline(self) -> None:
        intent = self.router.route("play music")
        self.assertEqual(intent.tool, "media_control")
        valid, validated_args, _ = self.registry.validate_tool_call(intent.tool, intent.arguments)
        self.assertTrue(valid)

        with patch("gui_controller.ctypes.windll.user32.keybd_event"):
            result = self.gui.execute(intent.tool, validated_args)
            self.assertTrue(result.ok)


class TestSystemInfoAction(unittest.TestCase):
    """Test system_info schema, routing, and non-destructive execution."""

    def setUp(self) -> None:
        self.router = IntentRouter()
        self.registry = get_tool_registry()
        self.gui = GUIController(MagicMock(), lambda _x: True)

    def test_schema_validation(self) -> None:
        valid, args, err = self.registry.validate_tool_call("system_info", {})
        self.assertTrue(valid, f"Validation failed: {err}")
        self.assertTrue(args.get("include_battery"))

        valid, args, _ = self.registry.validate_tool_call("system_info", {"include_battery": False})
        self.assertTrue(valid)
        self.assertFalse(args.get("include_battery"))

    def test_routing(self) -> None:
        phrases = [
            "system info",
            "system status",
            "system specs",
            "battery status",
            "battery level",
            "how much ram",
            "memory usage",
            "disk space",
            "hardware status",
            "hardware telemetry",
        ]
        for p in phrases:
            intent = self.router.route(p)
            self.assertEqual(intent.tool, "system_info", f"Failed tool route for '{p}'")

    def test_execution(self) -> None:
        res = self.gui.system_info(include_battery=True)
        self.assertTrue(res.ok)
        self.assertIn("os", res.data)
        self.assertIn("cpu_cores", res.data)
        self.assertIn("ram_total_gb", res.data)
        self.assertIn("disk_free_gb", res.data)
        self.assertIn("System Telemetry:", res.message)

    def test_hardware_mode_permission(self) -> None:
        from modes import ModeManager
        modes = ModeManager(initial_mode="hardware")
        self.assertTrue(modes.is_tool_allowed("system_info"))


if __name__ == "__main__":
    unittest.main()
