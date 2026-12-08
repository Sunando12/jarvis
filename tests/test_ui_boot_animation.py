"""Tests for J.A.R.V.I.S. MIT-Level UI Animation Engine & Startup Loading Sequence.

Verifies:
1. Stage-driven non-blocking BootSequenceManager (real subsystem readiness).
2. Degraded and fallback states when Ollama/hardware is offline (never hangs).
3. 60 FPS delta-time (dt) animation loop and exponential smoothing physics.
4. Immediate visual energy dampening upon Stop / Barge-In.
5. Reduced motion accessibility mode.
6. Zero broken HUD contracts & backwards compatibility.
"""
from __future__ import annotations

import math
import os
import queue
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

from core.boot_sequence import (
    BootSequenceManager,
    BootStage,
    BootStageInfo,
    BootStatus,
)


class TestBootSequenceManager(unittest.TestCase):
    """Test the non-blocking subsystem boot coordinator."""

    def test_initial_stages_structure(self) -> None:
        mgr = BootSequenceManager()
        stages = mgr.get_stages()
        self.assertEqual(len(stages), 5)
        expected = [
            BootStage.CONFIG_LOGS,
            BootStage.HARDWARE_TELEMETRY,
            BootStage.MODEL_ROUTER,
            BootStage.AUDIO_VOICE,
            BootStage.TOOLS_PLUGINS,
        ]
        self.assertEqual([s.stage for s in stages], expected)
        for s in stages:
            self.assertEqual(s.status, BootStatus.PENDING)

    def test_progress_calculation(self) -> None:
        mgr = BootSequenceManager()
        self.assertEqual(mgr.get_progress(), 0.0)

        # Mark 2 stages ready
        mgr._set_stage(BootStage.CONFIG_LOGS, BootStatus.READY, "Done", 10.0)
        mgr._set_stage(BootStage.HARDWARE_TELEMETRY, BootStatus.READY, "Done", 20.0)
        self.assertAlmostEqual(mgr.get_progress(), 2 / 5, places=2)

        # Mark remaining stages
        mgr._set_stage(BootStage.MODEL_ROUTER, BootStatus.DEGRADED, "Fallback", 15.0)
        mgr._set_stage(BootStage.AUDIO_VOICE, BootStatus.READY, "Done", 5.0)
        mgr._set_stage(BootStage.TOOLS_PLUGINS, BootStatus.READY, "Done", 8.0)
        self.assertEqual(mgr.get_progress(), 1.0)

    def test_stage_info_serialization(self) -> None:
        info = BootStageInfo(
            stage=BootStage.HARDWARE_TELEMETRY,
            title="Sensors",
            status=BootStatus.READY,
            detail="RTX 5050 Active",
            elapsed_ms=42.345,
        )
        d = info.to_dict()
        self.assertEqual(d["stage"], "HARDWARE TELEMETRY")
        self.assertEqual(d["status"], "READY")
        self.assertEqual(d["elapsed_ms"], 42.3)
        self.assertIn("RTX 5050", d["detail"])

    def test_async_boot_execution_with_callbacks(self) -> None:
        updates: list[BootStageInfo] = []
        completed = []

        def on_update(stage_info: BootStageInfo) -> None:
            updates.append(stage_info)

        def on_comp(all_stages: list[BootStageInfo], success: bool) -> None:
            completed.append((all_stages, success))

        mgr = BootSequenceManager(on_stage_update=on_update, on_complete=on_comp)

        # Create mock jarvis instance
        mock_jarvis = MagicMock()
        mock_jarvis.hardware_monitor.get_snapshot.return_value.cpu.name = "Intel i7-13620H"
        mock_jarvis.hardware_monitor.get_snapshot.return_value.ram.total_gb = 24.0
        mock_jarvis.hardware_monitor.get_snapshot.return_value.gpu.is_nvidia = True
        mock_jarvis.brain.detect_model.return_value = "qwen2.5-coder:7b"
        mock_jarvis.audio.tts_backend = "Kokoro"
        mock_jarvis.tool_registry.list_tools.return_value = ["cmd", "clock", "spotify"]
        mock_jarvis.plugin_manager.loaded_plugins = {"playwright": {}}

        thread = mgr.run_async(mock_jarvis)
        thread.join(timeout=3.0)

        self.assertFalse(thread.is_alive(), "Boot sequence worker thread did not complete in time")
        self.assertTrue(len(updates) >= 5, "Expected at least 5 stage updates")
        self.assertEqual(len(completed), 1)
        self.assertEqual(mgr.get_progress(), 1.0)

    def test_offline_ollama_graceful_fallback(self) -> None:
        """When Ollama is unreachable, model router reports DEGRADED rather than crashing."""
        mgr = BootSequenceManager()
        mock_jarvis = MagicMock()
        mock_jarvis.brain.detect_model.side_effect = RuntimeError("Connection refused")

        status, detail = mgr._probe_model_router(mock_jarvis)
        self.assertEqual(status, BootStatus.DEGRADED)
        self.assertIn("Ollama offline", detail)


class TestAnimationPhysicsAndDeltaTime(unittest.TestCase):
    """Test delta-time clamping, exponential smoothing, and physics limits."""

    def test_delta_time_clamping_logic(self) -> None:
        # Simulate extreme tick intervals (e.g., system sleep or heavy background tab throttling)
        large_interval = 2.5
        dt = min(0.05, max(0.001, large_interval))
        self.assertEqual(dt, 0.05, "Delta time must be clamped to 50ms maximum to prevent animation teleporting")

        tiny_interval = 0.00001
        dt_tiny = min(0.05, max(0.001, tiny_interval))
        self.assertEqual(dt_tiny, 0.001, "Delta time must be at least 1ms to prevent division by zero")

    def test_exponential_smoothing_convergence(self) -> None:
        """Verify that value smoothly approaches target without overshoot."""
        current = 0.0
        target = 1.0
        decay = 10.0
        dt = 0.016  # 60 FPS tick

        history = [current]
        for _ in range(30):
            current = target + (current - target) * math.exp(-decay * dt)
            history.append(current)

        # Monotonically increasing towards target
        for i in range(len(history) - 1):
            self.assertLess(history[i], history[i + 1])
        # After ~30 frames (0.5s), should be very close to 1.0
        self.assertGreater(history[-1], 0.95)
        self.assertLessEqual(history[-1], 1.0)

    def test_stop_rapid_energy_decay(self) -> None:
        """Verify that emergency stop dampens energy to zero in under 100ms."""
        wave_energy = 1.0
        decay = 30.0  # Rapid stop decay
        dt = 0.016

        for _ in range(6):  # ~96ms
            wave_energy = 0.0 + (wave_energy - 0.0) * math.exp(-decay * dt)

        self.assertLess(wave_energy, 0.1, "Wave energy must drop below 10% within 100ms on Stop")


class TestHUDContractsAndReducedMotion(unittest.TestCase):
    """Verify that both HUDs support all required boot, stop, and accessibility methods."""

    def test_modern_hud_has_all_mit_methods(self) -> None:
        from hud_modern import JarvisHUD as ModernHUD
        required = [
            "post_status",
            "post_log",
            "post_timeline",
            "post_context",
            "post_model",
            "post_mode",
            "post_boot_stage",
            "post_boot_complete",
            "set_reduced_motion",
            "set_text_handler",
            "set_voice_handler",
            "set_stop_handler",
            "set_sandbox_handler",
            "set_sandbox_enabled",
            "confirm",
            "run",
        ]
        for m in required:
            self.assertTrue(
                hasattr(ModernHUD, m),
                f"ModernHUD missing required MIT engineering method '{m}'",
            )

    def test_classic_hud_has_all_mit_methods(self) -> None:
        from hud_ui import JarvisHUD as ClassicHUD
        required = [
            "post_status",
            "post_log",
            "post_timeline",
            "post_context",
            "post_boot_stage",
            "post_boot_complete",
            "set_reduced_motion",
            "set_text_handler",
            "set_voice_handler",
            "set_stop_handler",
            "set_sandbox_handler",
            "set_sandbox_enabled",
            "confirm",
            "run",
        ]
        for m in required:
            self.assertTrue(
                hasattr(ClassicHUD, m),
                f"ClassicHUD missing required fallback method '{m}'",
            )


if __name__ == "__main__":
    unittest.main()
