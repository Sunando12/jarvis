"""Unit tests for UI Sandbox mode toggle, CMD, file/folder opening, Clock app, and Task Manager."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from config import SETTINGS
from gui_controller import GUIController, ActionResult
from intent_router import IntentRouter
from tools.registry import get_tool_registry


class TestSandboxMode(unittest.TestCase):
    def setUp(self) -> None:
        self.logs: list[str] = []
        self.confirm_mock = MagicMock(return_value=True)
        self.gui = GUIController(log=self.logs.append, confirm=self.confirm_mock)

    def test_sandbox_default_state(self) -> None:
        self.assertTrue(self.gui.sandbox_mode)

    def test_sandbox_toggle(self) -> None:
        self.gui.set_sandbox_mode(False)
        self.assertFalse(self.gui.sandbox_mode)
        self.assertIn("OFF (Unrestricted)", self.logs[-1])

        self.gui.set_sandbox_mode(True)
        self.assertTrue(self.gui.sandbox_mode)
        self.assertIn("ON (Guarded)", self.logs[-1])

    def test_sandbox_on_blocks_dangerous_actions_without_confirmation(self) -> None:
        self.gui.set_sandbox_mode(True)
        self.confirm_mock.return_value = False

        res = self.gui.close_window()
        self.assertFalse(res.ok)
        self.assertIn("cancelled", res.message.lower())

    def test_sandbox_off_bypasses_confirmation(self) -> None:
        self.gui.set_sandbox_mode(False)
        self.confirm_mock.return_value = False  # Should be bypassed entirely

        with patch.object(self.gui, "press_shortcut", return_value=ActionResult(True, "Pressed Alt+F4", {})):
            res = self.gui.close_window()
            self.assertTrue(res.ok)
            # Confirmation prompt was not called
            self.confirm_mock.assert_not_called()


class TestWindowsActionFixes(unittest.TestCase):
    def setUp(self) -> None:
        self.logs: list[str] = []
        self.confirm_mock = MagicMock(return_value=True)
        self.gui = GUIController(log=self.logs.append, confirm=self.confirm_mock)

    @patch("subprocess.Popen")
    def test_cmd_launches_with_create_new_console(self, mock_popen: MagicMock) -> None:
        mock_proc = MagicMock()
        mock_proc.pid = 4321
        mock_popen.return_value = mock_proc

        self.gui.set_sandbox_mode(False)
        res = self.gui.open_command_prompt()
        self.assertTrue(res.ok)
        self.assertIn("PID 4321", res.message)

        # Verify creationflags included CREATE_NEW_CONSOLE
        mock_popen.assert_called_once()
        _, kwargs = mock_popen.call_args
        self.assertEqual(kwargs.get("creationflags"), subprocess.CREATE_NEW_CONSOLE)

    @patch("os.startfile")
    def test_open_file_or_folder_valid_path(self, mock_startfile: MagicMock) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            res = self.gui.open_file_or_folder(temp_dir)
            self.assertTrue(res.ok)
            self.assertIn("folder", res.message.lower())
            mock_startfile.assert_called_once_with(str(Path(temp_dir).resolve()))

    def test_open_file_or_folder_non_existent(self) -> None:
        fake_path = r"C:\fake_non_existent_directory_99999\file.txt"
        res = self.gui.open_file_or_folder(fake_path)
        self.assertFalse(res.ok)
        self.assertIn("Path does not exist", res.message)

    @patch("os.startfile")
    def test_open_file_or_folder_strips_quotes_and_spaces(self, mock_startfile: MagicMock) -> None:
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf:
            temp_path = tf.name

        try:
            quoted_input = f'  "{temp_path}"  '
            res = self.gui.open_file_or_folder(quoted_input)
            self.assertTrue(res.ok)
            mock_startfile.assert_called_once_with(str(Path(temp_path).resolve()))
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    @patch("os.startfile")
    def test_open_clock_protocol(self, mock_startfile: MagicMock) -> None:
        res = self.gui.open_application("clock")
        self.assertTrue(res.ok)
        mock_startfile.assert_called_once_with("ms-clock:")

    @patch("os.startfile")
    def test_open_taskmgr_system32(self, mock_startfile: MagicMock) -> None:
        res = self.gui.open_application("task manager")
        self.assertTrue(res.ok)
        mock_startfile.assert_called_once()
        called_target = mock_startfile.call_args[0][0].lower()
        self.assertTrue(called_target.endswith("taskmgr.exe"))


class TestIntentRouterSandboxAndActions(unittest.TestCase):
    def setUp(self) -> None:
        self.router = IntentRouter()

    def test_sandbox_intents(self) -> None:
        r1 = self.router.route("enable sandbox")
        self.assertEqual(r1.name, "set_sandbox")
        self.assertTrue(r1.arguments.get("enabled"))

        r2 = self.router.route("sandbox off")
        self.assertEqual(r2.name, "set_sandbox")
        self.assertFalse(r2.arguments.get("enabled"))

        r3 = self.router.route("toggle sandbox")
        self.assertEqual(r3.name, "toggle_sandbox")

        r4 = self.router.route("is sandbox on")
        self.assertEqual(r4.name, "query_sandbox")

    def test_cmd_intent(self) -> None:
        r = self.router.route("open cmd")
        self.assertEqual(r.tool, "open_command_prompt")

        r2 = self.router.route("launch command prompt")
        self.assertEqual(r2.tool, "open_command_prompt")

    def test_clock_intent(self) -> None:
        r = self.router.route("open clock")
        self.assertEqual(r.tool, "open_application")
        self.assertEqual(r.arguments.get("name"), "ms-clock:")

    def test_task_manager_intent(self) -> None:
        r = self.router.route("open task manager")
        self.assertEqual(r.tool, "open_application")
        self.assertEqual(r.arguments.get("name"), "taskmgr.exe")

    def test_file_folder_intent(self) -> None:
        r = self.router.route("open folder C:\\Users\\Public")
        self.assertEqual(r.tool, "open_file_or_folder")
        self.assertEqual(r.arguments.get("path"), "C:\\Users\\Public")

        r2 = self.router.route(r"browse path D:\Projects\App")
        self.assertEqual(r2.tool, "open_file_or_folder")
        self.assertEqual(r2.arguments.get("path"), r"D:\Projects\App")


class TestToolRegistryNewActions(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = get_tool_registry()

    def test_open_file_or_folder_schema(self) -> None:
        valid, args, err = self.registry.validate_tool_call("open_file_or_folder", {"path": "C:\\Docs"})
        self.assertTrue(valid)
        self.assertEqual(args["path"], "C:\\Docs")

        invalid, _, err = self.registry.validate_tool_call("open_file_or_folder", {"path": ""})
        self.assertFalse(invalid)

    def test_open_command_prompt_schema(self) -> None:
        valid, args, err = self.registry.validate_tool_call("open_command_prompt", {})
        self.assertTrue(valid)

        valid2, args2, err2 = self.registry.validate_tool_call("open_command_prompt", {"command": "dir"})
        self.assertTrue(valid2)
        self.assertEqual(args2["command"], "dir")


if __name__ == "__main__":
    unittest.main()
