"""Unit and integration tests for J.A.R.V.I.S. hardware telemetry system."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from core.hardware_monitor import (
    CPUTelemetry,
    GPUTelemetry,
    HardwareMonitor,
    RAMTelemetry,
    SystemTelemetry,
    TelemetrySnapshot,
    get_hardware_monitor,
)
from gui_controller import GUIController
from intent_router import IntentRouter
from tools.schemas import SystemInfoArgs


class TestHardwareMonitor(unittest.TestCase):
    def setUp(self) -> None:
        self.monitor = get_hardware_monitor()

    def test_live_snapshot_cpu(self) -> None:
        snap = self.monitor.get_snapshot()
        self.assertIsInstance(snap.cpu, CPUTelemetry)
        self.assertGreater(snap.cpu.physical_cores, 0)
        self.assertGreaterEqual(snap.cpu.logical_cores, snap.cpu.physical_cores)
        self.assertGreaterEqual(snap.cpu.load_percent, 0.0)
        self.assertLessEqual(snap.cpu.load_percent, 100.0)
        self.assertIn(snap.cpu.health_status, {"NORMAL", "ELEVATED", "HIGH LOAD"})
        self.assertTrue(len(snap.cpu.name) > 0)

    def test_live_snapshot_ram(self) -> None:
        snap = self.monitor.get_snapshot()
        self.assertIsInstance(snap.ram, RAMTelemetry)
        self.assertGreater(snap.ram.total_gb, 0.0)
        self.assertGreater(snap.ram.used_gb, 0.0)
        self.assertGreaterEqual(snap.ram.used_percent, 0.0)
        self.assertLessEqual(snap.ram.used_percent, 100.0)
        self.assertIn("DDR", snap.ram.memory_type)

    def test_live_snapshot_gpu(self) -> None:
        snap = self.monitor.get_snapshot()
        self.assertIsInstance(snap.gpu, GPUTelemetry)
        if snap.gpu.is_nvidia:
            self.assertIn("NVIDIA", snap.gpu.name.upper())
            self.assertGreater(snap.gpu.vram_total_gb, 0.0)
            if snap.gpu.temp_c is not None:
                self.assertGreater(snap.gpu.temp_c, 0.0)
                self.assertLess(snap.gpu.temp_c, 120.0)

    def test_sensor_no_guessing_rule(self) -> None:
        """Verify strict rule: If temperature sensor is unavailable, never fake numbers."""
        cpu = CPUTelemetry(temp_c=None)
        self.assertIsNone(cpu.temp_c)
        self.assertEqual(cpu.temp_str, "N/A (Driver-Gated)")

    def test_hud_summary_format(self) -> None:
        summary = self.monitor.format_hud_summary()
        self.assertIn("CPU_NAME", summary)
        self.assertIn("CPU_VAL", summary)
        self.assertIn("RAM_VAL", summary)
        self.assertIn("RAM_SPEC", summary)
        self.assertIn("GPU_NAME", summary)
        self.assertIn("GPU_VAL", summary)
        self.assertIn("PWR_VAL", summary)
        self.assertIn("DISK_VAL", summary)

    def test_voice_summary_format(self) -> None:
        voice_text = self.monitor.format_voice_summary()
        self.assertIsInstance(voice_text, str)
        self.assertIn("load", voice_text.lower())
        self.assertIn("memory", voice_text.lower())

    def test_diagnostic_report_format(self) -> None:
        report = self.monitor.format_diagnostic_report()
        self.assertIn("HARDWARE TELEMETRY REPORT", report)
        self.assertIn("[CPU - PROCESSOR]", report)
        self.assertIn("[RAM - SYSTEM MEMORY]", report)
        self.assertIn("[GPU - GRAPHICS ACCELERATOR]", report)

    def test_graceful_nvml_error_fallback(self) -> None:
        """Test fallback when NVML fails or raises an unexpected exception."""
        with patch.object(self.monitor, "_query_gpu_nvidia_smi") as mock_smi:
            mock_smi.return_value = GPUTelemetry(name="Simulated Fallback GPU", is_nvidia=True)
            self.monitor._nvml_initialized = False
            self.monitor._last_smi_time = 0.0
            if hasattr(self.monitor, "_cached_smi_gpu"):
                delattr(self.monitor, "_cached_smi_gpu")
            gpu = self.monitor._query_live_telemetry().gpu
            self.assertEqual(gpu.name, "Simulated Fallback GPU")


class TestHardwareToolRouting(unittest.TestCase):
    def setUp(self) -> None:
        self.router = IntentRouter()
        self.gui = GUIController()

    def test_cpu_routing(self) -> None:
        for prompt in ["how is my cpu", "cpu usage", "what is my cpu load", "processor status"]:
            intent = self.router.route(prompt)
            self.assertEqual(intent.name, "system_info", f"Failed on: {prompt}")
            self.assertEqual(intent.tool, "system_info")
            self.assertEqual(intent.arguments.get("target"), "cpu")

    def test_gpu_routing(self) -> None:
        for prompt in ["gpu status", "rtx 5050 temp", "is my rtx 5050 overheating", "vram usage"]:
            intent = self.router.route(prompt)
            self.assertEqual(intent.name, "system_info", f"Failed on: {prompt}")
            self.assertEqual(intent.tool, "system_info")
            self.assertEqual(intent.arguments.get("target"), "gpu")

    def test_ram_routing(self) -> None:
        for prompt in ["how much ram", "ram usage", "memory status", "how much memory"]:
            intent = self.router.route(prompt)
            self.assertEqual(intent.name, "system_info", f"Failed on: {prompt}")
            self.assertEqual(intent.tool, "system_info")
            self.assertEqual(intent.arguments.get("target"), "ram")

    def test_gui_system_info_targets(self) -> None:
        res_cpu = self.gui.system_info(target="cpu")
        self.assertTrue(res_cpu.ok)
        self.assertIn("load", res_cpu.message.lower())

        res_gpu = self.gui.system_info(target="gpu")
        self.assertTrue(res_gpu.ok)
        self.assertIn("nvidia", res_gpu.message.lower())

        res_ram = self.gui.system_info(target="ram")
        self.assertTrue(res_ram.ok)
        self.assertIn("gb", res_ram.message.lower())

        res_all = self.gui.system_info(target="all")
        self.assertTrue(res_all.ok)
        self.assertGreater(len(res_all.message), 20)

    def test_schema_validation(self) -> None:
        valid_cpu = SystemInfoArgs(target="cpu")
        self.assertEqual(valid_cpu.target, "cpu")

        valid_gpu = SystemInfoArgs(target="gpu")
        self.assertEqual(valid_gpu.target, "gpu")

        with self.assertRaises(Exception):
            SystemInfoArgs(target="nonexistent_sensor")  # type: ignore


if __name__ == "__main__":
    unittest.main()
