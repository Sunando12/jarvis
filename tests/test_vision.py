"""Unit tests for Screen Vision & Visual Analysis module."""
from __future__ import annotations

import io
import json
import unittest
from unittest.mock import MagicMock, patch

from intent_router import IntentRouter
from tools.registry import ToolRegistry
from tools.schemas import AnalyzeScreenArgs
from vision.screen_analyzer import ScreenAnalyzer


class TestScreenAnalyzer(unittest.TestCase):
    def setUp(self) -> None:
        self.logs: list[str] = []
        self.analyzer = ScreenAnalyzer(
            ollama_url="http://127.0.0.1:11434",
            vision_model="llava:latest",
            log_callback=self.logs.append,
        )

    def test_tool_schema_and_registration(self) -> None:
        registry = ToolRegistry()
        self.assertTrue(registry.is_known_tool("analyze_screen"))
        valid, args, err = registry.validate_tool_call("analyze_screen", {"prompt": "Inspect IDE"})
        self.assertTrue(valid)
        self.assertEqual(args.get("prompt"), "Inspect IDE")

    def test_intent_routing_screen_vision(self) -> None:
        router = IntentRouter()
        queries = [
            "analyze screen",
            "inspect screen",
            "read screen",
            "look at the screen and explain",
        ]
        for q in queries:
            routed = router.route(q)
            self.assertEqual(routed.name, "analyze_screen", f"Failed for query: {q}")
            self.assertEqual(routed.tool, "analyze_screen")

    def test_capture_screen_bytes_bounded_dimensions(self) -> None:
        # Mock ImageGrab.grab() returning a 3840x2160 4K synthetic image
        try:
            from PIL import Image
            fake_4k = Image.new("RGB", (3840, 2160), color="blue")
            with patch("PIL.ImageGrab.grab", return_value=fake_4k):
                img_bytes = self.analyzer.capture_screen_bytes(max_dim=1024)
                self.assertIsNotNone(img_bytes)
                # Verify that the decoded image respects the 1024 max dimension bound
                decoded = Image.open(io.BytesIO(img_bytes))
                self.assertLessEqual(max(decoded.width, decoded.height), 1024)
        except ImportError:
            self.skipTest("PIL is not installed")

    def test_analyze_screen_successful_inference(self) -> None:
        fake_response = json.dumps({"response": "The screen shows a code editor with Python files."}).encode("utf-8")

        mock_resp = MagicMock()
        mock_resp.read.return_value = fake_response
        mock_resp.__enter__.return_value = mock_resp

        with patch.object(self.analyzer, "capture_screen_bytes", return_value=b"fake_jpeg_bytes"), \
             patch("urllib.request.urlopen", return_value=mock_resp):
            res = self.analyzer.analyze_screen(prompt="What is open?")
            self.assertTrue(res.ok)
            self.assertIn("Visual Screen Analysis", res.message)
            self.assertIn("code editor", res.message)

    def test_analyze_screen_offline_graceful_error(self) -> None:
        with patch.object(self.analyzer, "capture_screen_bytes", return_value=b"fake_jpeg_bytes"), \
             patch("urllib.request.urlopen", side_effect=Exception("Connection refused")):
            res = self.analyzer.analyze_screen()
            self.assertFalse(res.ok)
            self.assertIn("unavailable", res.message.lower())


if __name__ == "__main__":
    unittest.main()
