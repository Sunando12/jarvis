"""Comprehensive test suite for J.A.R.V.I.S. Stop, Cancel, and Barge-In handling."""
from __future__ import annotations

import queue
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from hud_modern import JarvisHUD
from llm_brain import BrainReply, OllamaBrain
from main import Jarvis


class TestStopMidStream(unittest.TestCase):
    """Test aborting simulated and real-time streaming LLM outputs."""

    def test_streaming_aborts_immediately_on_event(self) -> None:
        brain = OllamaBrain()
        brain.model = "qwen2.5-coder:7b"
        abort_event = threading.Event()

        fake_lines = [
            b'{"message": {"content": "Hello "}}\n',
            b'{"message": {"content": "sir. "}}\n',
            b'{"message": {"content": "This is a long "}}\n',
            b'{"message": {"content": "response that should be "}}\n',
            b'{"message": {"content": "aborted early."}}\n',
        ]

        class MockResponse:
            def __init__(self) -> None:
                self.closed = False

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                self.closed = True

            def __iter__(self):
                for line in fake_lines:
                    # Set abort event after first sentence
                    if b"sir." in line:
                        abort_event.set()
                    yield line

            def close(self):
                self.closed = True

        mock_resp = MockResponse()

        with patch("llm_brain.urlopen", return_value=mock_resp):
            sentences = []
            for sentence in brain.stream_chat_sentences(
                [{"role": "user", "content": "hi"}],
                abort_event=abort_event,
            ):
                sentences.append(sentence)

        # Ensure generator stopped after abort event
        self.assertLessEqual(len(sentences), 1)
        self.assertTrue(mock_resp.closed or abort_event.is_set())

    def test_streaming_exits_instantly_if_already_aborted(self) -> None:
        brain = OllamaBrain()
        brain.model = "qwen2.5-coder:7b"
        abort_event = threading.Event()
        abort_event.set()

        sentences = list(brain.stream_chat_sentences(
            [{"role": "user", "content": "hi"}],
            abort_event=abort_event,
        ))
        self.assertEqual(len(sentences), 0)

    def test_chat_planner_aborts_instantly_if_event_set(self) -> None:
        brain = OllamaBrain()
        brain.model = "qwen2.5-coder:7b"
        abort_event = threading.Event()
        abort_event.set()

        reply = brain.chat(
            [{"role": "user", "content": "build calculator"}],
            abort_event=abort_event,
        )
        self.assertEqual(reply.text, "")
        self.assertEqual(reply.tool_calls, [])


class TestStopMidAudio(unittest.TestCase):
    """Test aborting speech playback and clearing audio queues."""

    def test_audio_interrupt_clears_queue(self) -> None:
        from audio_io import AudioIO

        mock_status = MagicMock()
        mock_log = MagicMock()
        audio = AudioIO(mock_status, mock_log)

        # Enqueue multiple sentences into the TTS engine
        audio._tts.speak("Sentence one.")
        audio._tts.speak("Sentence two.")
        audio._tts.speak("Sentence three.")

        # Interrupt
        audio.interrupt()

        # Speech queue should be emptied
        self.assertTrue(audio._tts._speech_queue.empty())
        audio._tts.shutdown()


class TestStopEdgeCases(unittest.TestCase):
    """Test rapid repeated Stop triggers, stopping when idle, and prompt immediately after stop."""

    def setUp(self) -> None:
        mock_hud = MagicMock()
        mock_hud.status = MagicMock()
        mock_hud.status.get.return_value = "IDLE"
        mock_hud.context = MagicMock()
        mock_hud.privacy = MagicMock()
        mock_hud.sandbox_enabled = MagicMock()
        mock_hud.sandbox_enabled.get.return_value = True
        with patch("main.setup_logging"):
            self.jarvis = Jarvis(hud=mock_hud)

    def tearDown(self) -> None:
        if hasattr(self, "jarvis"):
            self.jarvis.shutdown()

    def test_stop_when_idle(self) -> None:
        """Calling abort when nothing is running should be completely safe."""
        self.assertFalse(self.jarvis._abort_event.is_set())
        self.jarvis.abort()
        self.assertTrue(self.jarvis._abort_event.is_set())

    def test_rapid_repeated_stops(self) -> None:
        """Rapid repeated stop clicks should never raise an exception or deadlock."""
        for _ in range(50):
            self.jarvis.abort()
        self.assertTrue(self.jarvis._abort_event.is_set())

    def test_prompt_immediately_after_stop(self) -> None:
        """Starting a new command after stopping must reset the abort event cleanly."""
        self.jarvis.abort()
        self.assertTrue(self.jarvis._abort_event.is_set())

        # Start a fast local command
        with patch.object(self.jarvis.router, "route") as mock_route:
            from intent_router import RoutedIntent
            mock_route.return_value = RoutedIntent("greeting", 0.98)
            self.jarvis._run("hello")

        # After _run starts, _abort_event must have been cleared
        self.assertFalse(self.jarvis._abort_event.is_set())

    def test_barge_in_on_new_submit(self) -> None:
        """Submitting new input while audio is speaking halts previous audio immediately."""
        with patch.object(self.jarvis.audio, "is_speaking", return_value=True), \
             patch.object(self.jarvis.audio, "interrupt") as mock_interrupt:
            self.jarvis.submit("stop and do this instead")
            mock_interrupt.assert_called_once()


class TestHUDStopButtonWiring(unittest.TestCase):
    """Test HUD STOP button and Escape key event propagation."""

    def test_hud_registers_and_triggers_stop_handler(self) -> None:
        hud = JarvisHUD()
        handler_called = []

        hud.set_stop_handler(lambda: handler_called.append(True))
        hud._trigger_stop()

        self.assertEqual(len(handler_called), 1)

    def test_hud_stop_without_handler_does_not_crash(self) -> None:
        hud = JarvisHUD()
        # Should safely log without throwing AttributeError
        hud._trigger_stop()


class TestWatchdogAutoRecovery(unittest.TestCase):
    """Test background watchdog hang detection, recovery callback, and Ollama health ping."""

    def test_watchdog_idle_not_hung(self) -> None:
        from watchdog import AssistantWatchdog
        dog = AssistantWatchdog(max_processing_seconds=5.0)
        self.assertFalse(dog.is_hung())

    def test_watchdog_detects_hang(self) -> None:
        from watchdog import AssistantWatchdog
        dog = AssistantWatchdog(max_processing_seconds=0.01)
        dog.notify_start("test long action")
        time.sleep(0.02)
        self.assertTrue(dog.is_hung())
        dog.notify_finish()
        self.assertFalse(dog.is_hung())

    def test_watchdog_triggers_recovery_callback(self) -> None:
        from watchdog import AssistantWatchdog
        recovered = []
        dog = AssistantWatchdog(
            on_hang_detected=lambda: recovered.append(True),
            max_processing_seconds=0.01,
        )
        dog.notify_start("hanging prompt")
        dog.trigger_recovery()
        self.assertEqual(len(recovered), 1)
        self.assertFalse(dog.is_hung())

    def test_watchdog_ollama_unreachable_safe_fallback(self) -> None:
        from watchdog import AssistantWatchdog
        dog = AssistantWatchdog()
        alive = dog.check_ollama_health(timeout_s=0.2)
        self.assertIsInstance(alive, bool)

    def test_watchdog_lifecycle_start_stop(self) -> None:
        from watchdog import AssistantWatchdog
        dog = AssistantWatchdog(check_interval_seconds=0.1)
        dog.start()
        self.assertTrue(dog._monitor_thread.is_alive())
        dog.stop()
        self.assertIsNone(dog._monitor_thread)


if __name__ == "__main__":
    unittest.main()
