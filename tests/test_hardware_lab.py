"""Unit tests for Hardware Lab & Embedded Systems tools."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from hardware_lab.embedded_tools import HardwareLab, PINOUT_DATABASE
from intent_router import IntentRouter
from tools.registry import ToolRegistry


class TestHardwareLab(unittest.TestCase):
    def setUp(self) -> None:
        self.logs: list[str] = []
        self.lab = HardwareLab(log_callback=self.logs.append)

    def test_tool_registry_and_schemas(self) -> None:
        registry = ToolRegistry()
        self.assertTrue(registry.is_known_tool("list_serial_ports"))
        self.assertTrue(registry.is_known_tool("lookup_pinout"))
        valid, args, err = registry.validate_tool_call("lookup_pinout", {"board_or_chip": "esp32"})
        self.assertTrue(valid)

    def test_intent_routing_hardware_lab(self) -> None:
        router = IntentRouter()
        queries = [
            ("list serial ports", "list_serial_ports"),
            ("list com ports", "list_serial_ports"),
            ("esp32 pinout", "lookup_pinout"),
            ("pinout for arduino uno", "lookup_pinout"),
            ("raspberry pi pico pinout", "lookup_pinout"),
        ]
        for q, expected_intent in queries:
            routed = router.route(q)
            self.assertEqual(routed.name, expected_intent, f"Failed for {q}")

    def test_lookup_pinout_known_boards(self) -> None:
        # ESP32 check
        res = self.lab.lookup_pinout("esp32")
        self.assertTrue(res.ok)
        self.assertIn("ESP32 DevKit", res.message)
        self.assertIn("GPIO 21", res.message)
        self.assertIn("3.3V Logic", res.message)

        # Arduino Uno check
        res_uno = self.lab.lookup_pinout("arduino_uno")
        self.assertTrue(res_uno.ok)
        self.assertIn("ATmega328P", res_uno.message)
        self.assertIn("5V Logic", res_uno.message)

        # Raspberry Pi Pico check
        res_pico = self.lab.lookup_pinout("raspberry pi pico")
        self.assertTrue(res_pico.ok)
        self.assertIn("RP2040", res_pico.message)

    def test_lookup_pinout_unknown_board(self) -> None:
        res = self.lab.lookup_pinout("unknown_space_chip_9000")
        self.assertFalse(res.ok)
        self.assertIn("No pinout data found", res.message)
        self.assertIn("Available boards", res.message)

    def test_serial_port_discovery(self) -> None:
        # Mock comports via sys.modules so it works even if pyserial is not installed
        mock_port = MagicMock()
        mock_port.device = "COM3"
        mock_port.description = "Silicon Labs CP210x USB to UART Bridge"
        mock_port.hwid = "USB VID:PID=10C4:EA60"
        mock_port.manufacturer = "Silicon Labs"

        mock_serial = MagicMock()
        mock_serial.tools.list_ports.comports.return_value = [mock_port]

        with patch.dict("sys.modules", {"serial": mock_serial, "serial.tools": mock_serial.tools, "serial.tools.list_ports": mock_serial.tools.list_ports}):
            res = self.lab.list_serial_ports()
            self.assertTrue(res.ok)
            self.assertEqual(res.data.get("count"), 1)
            self.assertIn("COM3", res.message)
            self.assertIn("CP210x", res.message)

    def test_flash_firmware_dry_run(self) -> None:
        res = self.lab.flash_firmware(
            port="COM4",
            firmware_path="build/firmware.bin",
            chip="esp32",
            dry_run=True,
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.data.get("dry_run"))
        self.assertIn("[DRY-RUN]", res.message)
        self.assertIn("esptool.py", res.message)

    def test_flash_firmware_invalid_port_rejected(self) -> None:
        res = self.lab.flash_firmware(port="INVALID_PORT; rm -rf /", firmware_path="fw.bin")
        self.assertFalse(res.ok)
        self.assertIn("Invalid port format", res.message)


if __name__ == "__main__":
    unittest.main()
