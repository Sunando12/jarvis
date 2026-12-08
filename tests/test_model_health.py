"""Unit tests for the real-time Model Health engine and HUD telemetry."""
from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from core.model_health import (
    ModelHealthInfo,
    ModelHealthTracker,
    get_model_health_tracker,
)


class TestModelHealthDataClass(unittest.TestCase):
    def test_model_health_info_loaded(self) -> None:
        info = ModelHealthInfo(
            name="qwen2.5-coder:7b",
            role="FAST TIER",
            status="LOADED IN MEMORY",
            size_bytes=4_700_000_000,
            vram_bytes=4_700_000_000,
            latency_ms=14.2,
        )
        self.assertTrue(info.is_loaded)
        self.assertTrue(info.is_available)
        self.assertAlmostEqual(info.vram_gb, 4.38, places=1)
        self.assertAlmostEqual(info.size_gb, 4.38, places=1)

        d = info.to_dict()
        self.assertEqual(d["name"], "qwen2.5-coder:7b")
        self.assertEqual(d["role"], "FAST TIER")
        self.assertEqual(d["status"], "LOADED IN MEMORY")
        self.assertEqual(d["latency_ms"], 14.2)

    def test_model_health_info_available_not_loaded(self) -> None:
        info = ModelHealthInfo(
            name="qwen3.8-27b-64k:latest",
            role="HEAVY TIER",
            status="AVAILABLE",
            size_bytes=16_000_000_000,
            vram_bytes=0,
            latency_ms=28.5,
        )
        self.assertFalse(info.is_loaded)
        self.assertTrue(info.is_available)
        self.assertEqual(info.vram_gb, 0.0)
        self.assertGreater(info.size_gb, 14.0)

    def test_model_health_info_missing(self) -> None:
        info = ModelHealthInfo(
            name="nonexistent:model",
            role="IDLE",
            status="MISSING",
            error="Not pulled in Ollama",
        )
        self.assertFalse(info.is_loaded)
        self.assertFalse(info.is_available)
        self.assertEqual(info.error, "Not pulled in Ollama")


class TestModelHealthTracker(unittest.TestCase):
    def setUp(self) -> None:
        self.tracker = ModelHealthTracker(
            fast_model="qwen2.5-coder:7b",
            heavy_model="qwen3.8-27b-64k:latest",
            fallback_candidates=("qwen3-coder:latest",),
        )

    def test_determine_role(self) -> None:
        self.assertEqual(self.tracker._determine_role("qwen2.5-coder:7b"), "FAST TIER")
        self.assertEqual(self.tracker._determine_role("qwen3.8-27b-64k:latest"), "HEAVY TIER")
        self.assertEqual(self.tracker._determine_role("qwen3-coder:latest"), "FALLBACK")
        self.assertEqual(self.tracker._determine_role("random:model"), "IDLE")

    @patch.object(ModelHealthTracker, "_http_post")
    @patch.object(ModelHealthTracker, "_http_get")
    def test_poll_once_success(self, mock_get: MagicMock, mock_post: MagicMock) -> None:
        def side_effect_get(path: str, timeout: float = 3.0):
            if path == "/api/tags":
                return {
                    "models": [
                        {
                            "name": "qwen2.5-coder:7b",
                            "size": 4_700_000_000,
                            "details": {"parameter_size": "7B", "quantization_level": "Q4_K_M"},
                        },
                        {
                            "name": "qwen3.8-27b-64k:latest",
                            "size": 16_000_000_000,
                            "details": {"parameter_size": "27B", "quantization_level": "Q4_K_M"},
                        },
                    ]
                }
            elif path == "/api/ps":
                return {
                    "models": [
                        {
                            "name": "qwen2.5-coder:7b",
                            "size_vram": 4_700_000_000,
                        }
                    ]
                }
            return None

        mock_get.side_effect = side_effect_get
        mock_post.return_value = ({"status": "ok"}, 12.5)

        self.tracker.poll_once()
        self.assertTrue(self.tracker.is_server_online())

        fast = self.tracker.get_fast_model_health()
        self.assertIsNotNone(fast)
        assert fast is not None
        self.assertEqual(fast.status, "LOADED IN MEMORY")
        self.assertEqual(fast.role, "FAST TIER")
        self.assertEqual(fast.latency_ms, 12.5)

        heavy = self.tracker.get_heavy_model_health()
        self.assertIsNotNone(heavy)
        assert heavy is not None
        self.assertEqual(heavy.status, "AVAILABLE")
        self.assertEqual(heavy.role, "HEAVY TIER")

        fallback = self.tracker.get_model_health("qwen3-coder:latest")
        self.assertIsNotNone(fallback)
        assert fallback is not None
        self.assertEqual(fallback.status, "MISSING")

        summary = self.tracker.format_summary()
        self.assertIn("FAST TIER", summary)
        self.assertIn("qwen2.5-coder:7b", summary)
        self.assertIn("LOADED IN MEMORY", summary)

    @patch.object(ModelHealthTracker, "_http_get")
    def test_poll_once_server_offline(self, mock_get: MagicMock) -> None:
        mock_get.return_value = None

        self.tracker.poll_once()
        self.assertFalse(self.tracker.is_server_online())


class TestModelHealthHUDIntegration(unittest.TestCase):
    def test_hud_renders_model_health_dict(self) -> None:
        from hud_modern import JarvisHUD
        # Test helper method directly without launching full GUI loop
        hud = JarvisHUD.__new__(JarvisHUD)
        import tkinter as tk
        hud._telem_labels = {
            "FAST_MODEL": MagicMock(),
            "HEAVY_MODEL": MagicMock(),
            "BACKUP_MODEL": MagicMock(),
        }

        sample_data = {
            "qwen2.5-coder:7b": {
                "name": "qwen2.5-coder:7b",
                "role": "FAST TIER",
                "status": "LOADED IN MEMORY",
                "vram_gb": 4.4,
                "latency_ms": 11.8,
            },
            "qwen3.8-27b-64k:latest": {
                "name": "qwen3.8-27b-64k:latest",
                "role": "HEAVY TIER",
                "status": "AVAILABLE",
                "vram_gb": 0.0,
                "latency_ms": 24.2,
            },
        }

        JarvisHUD._render_model_health_data(hud, sample_data)
        hud._telem_labels["FAST_MODEL"].configure.assert_called_once()
        hud._telem_labels["HEAVY_MODEL"].configure.assert_called_once()


if __name__ == "__main__":
    unittest.main()
