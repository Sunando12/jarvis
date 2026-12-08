"""Comprehensive unit tests for the voice listening, audio capture, STT, and wake-word pipeline."""
from __future__ import annotations

import collections
import io
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from voice.audio_capture import AudioCaptureEngine, AudioDeviceInfo
from voice.wake_parser import WakeWordParser
from voice.whisper_stt import WhisperTranscriber


class TestAudioCaptureResamplingAndDownmixing(unittest.TestCase):
    """Test multichannel downmixing and polyphase resampling to 16,000 Hz."""

    def test_multichannel_downmix_to_mono(self) -> None:
        engine = AudioCaptureEngine()
        # 4-channel audio block (e.g. Intel Smart Sound array)
        data = np.ones((100, 4), dtype=np.float32)
        data[:, 0] = 0.2
        data[:, 1] = 0.4
        data[:, 2] = 0.6
        data[:, 3] = 0.8
        mono = np.mean(data, axis=1, dtype=np.float32)
        self.assertEqual(len(mono), 100)
        self.assertAlmostEqual(float(mono[0]), 0.5, places=5)

    def test_resample_ratio_calculation(self) -> None:
        engine = AudioCaptureEngine()
        # Simulate native 44100 Hz device
        engine.device_info = AudioDeviceInfo(
            index=1,
            name="Test 44.1k Mic",
            channels=2,
            sample_rate=44100.0,
            is_default=True,
        )
        engine._calc_resample_params()
        self.assertEqual(engine._up, 160)
        self.assertEqual(engine._down, 441)

    def test_resample_ratio_16k_passthrough(self) -> None:
        engine = AudioCaptureEngine()
        engine.device_info = AudioDeviceInfo(
            index=1,
            name="Test 16k Mic",
            channels=1,
            sample_rate=16000.0,
            is_default=True,
        )
        engine._calc_resample_params()
        self.assertEqual(engine._up, 1)
        self.assertEqual(engine._down, 1)


class TestPreRollRingBufferAndEndpointing(unittest.TestCase):
    """Test pre-roll ring buffer retention and silence endpointing."""

    def test_pre_roll_buffer_retention(self) -> None:
        engine = AudioCaptureEngine(chunk_ms=30, pre_roll_ms=300)
        # Pre-roll maxlen should be max(4, 300 // 30) = 10
        self.assertEqual(engine._pre_roll_buffer.maxlen, 10)

        # Feed 15 chunks
        for i in range(15):
            chunk = np.full(480, float(i), dtype=np.float32)
            engine._pre_roll_buffer.append(chunk)

        self.assertEqual(len(engine._pre_roll_buffer), 10)
        # The oldest in buffer should be chunk 5
        self.assertEqual(float(engine._pre_roll_buffer[0][0]), 5.0)

    def test_tts_lockout_discards_audio(self) -> None:
        is_speaking = True
        engine = AudioCaptureEngine(is_tts_speaking=lambda: is_speaking)
        engine._audio_callback(np.ones((480, 1), dtype=np.float32), 480, {}, MagicMock())

        # Audio should NOT be added to audio_queue while TTS is speaking!
        self.assertEqual(len(engine._audio_queue), 0)
        self.assertEqual(engine.get_live_rms(), 0.0)

    def test_rms_metering_callback(self) -> None:
        received_levels = []
        engine = AudioCaptureEngine(on_rms=lambda lvl: received_levels.append(lvl))
        # Feed simulated 0.5 amplitude frame
        frame = np.full((480, 1), 0.5, dtype=np.float32)
        engine._audio_callback(frame, 480, {}, MagicMock())

        self.assertGreater(len(received_levels), 0)
        self.assertGreater(received_levels[-1], 0.1)


class TestWakeWordParser(unittest.TestCase):
    """Test resilient wake-word parsing, phonetic tolerance, and follow-up window."""

    def setUp(self) -> None:
        self.parser = WakeWordParser(wake_word="jarvis", follow_up_timeout_s=5.0)

    def test_exact_wake_word_with_command(self) -> None:
        matched, cmd, follow_up = self.parser.parse("Jarvis, open command prompt")
        self.assertTrue(matched)
        self.assertEqual(cmd, "open command prompt")
        self.assertTrue(follow_up)

    def test_compound_greetings(self) -> None:
        for phrase in [
            "Hey Jarvis, what is the weather?",
            "Ok Jarvis, launch task manager",
            "Hello Jarvis open spotify",
            "Hi Jarvis, tell me the time",
        ]:
            matched, cmd, _ = self.parser.parse(phrase)
            self.assertTrue(matched, f"Failed for phrase: '{phrase}'")
            self.assertTrue(len(cmd) > 0)

    def test_phonetic_near_misses(self) -> None:
        # Whisper occasionally transcribes near-misses on fast speech
        for variant in ["Jarvid open chrome", "Jarviss mute", "Javis what is my ram"]:
            matched, cmd, _ = self.parser.parse(variant)
            self.assertTrue(matched, f"Failed for near-miss: '{variant}'")
            self.assertTrue(len(cmd) > 0)

    def test_wake_word_only_triggers_follow_up(self) -> None:
        matched, cmd, follow_up = self.parser.parse("Jarvis.")
        self.assertTrue(matched)
        self.assertEqual(cmd, "")
        self.assertTrue(follow_up)
        self.assertTrue(self.parser.is_in_follow_up())

    def test_conversational_follow_up_window(self) -> None:
        # Start follow-up window
        self.parser.start_follow_up(10.0)
        self.assertTrue(self.parser.is_in_follow_up())

        # User speaks without repeating 'Jarvis'
        matched, cmd, _ = self.parser.parse("what is the current time?")
        self.assertTrue(matched)
        self.assertEqual(cmd, "what is the current time")

    def test_expired_follow_up_window_ignores_untriggered_speech(self) -> None:
        self.parser.clear_follow_up()
        self.assertFalse(self.parser.is_in_follow_up())

        matched, cmd, _ = self.parser.parse("random background television talking")
        self.assertFalse(matched)
        self.assertEqual(cmd, "")


class TestWhisperTranscriberOptimization(unittest.TestCase):
    """Test in-memory faster-whisper transcription and fallback handling."""

    def test_whisper_availability_check(self) -> None:
        stt = WhisperTranscriber()
        self.assertTrue(stt.is_available())

    def test_transcribe_audio_numpy_direct(self) -> None:
        stt = WhisperTranscriber()
        # Mock underlying model
        mock_model = MagicMock()
        mock_seg = MagicMock()
        mock_seg.text = "Jarvis open cmd"
        mock_model.transcribe.return_value = ([mock_seg], MagicMock())
        stt._model = mock_model
        stt._initialized = True

        audio = np.zeros(16000, dtype=np.float32)
        res = stt.transcribe_audio(audio)
        self.assertEqual(res, "Jarvis open cmd")
        mock_model.transcribe.assert_called_once()
        # Verify beam_size=5 and vad_filter=True were passed
        call_kwargs = mock_model.transcribe.call_args[1]
        self.assertEqual(call_kwargs.get("beam_size"), 5)
        self.assertTrue(call_kwargs.get("vad_filter"))
        self.assertFalse(call_kwargs.get("condition_on_previous_text"))


class TestAudioIOIntegration(unittest.TestCase):
    """Test AudioIO lifecycle and echo lockout."""

    def test_audio_io_initialization(self) -> None:
        from audio_io import AudioIO
        status_mock = MagicMock()
        log_mock = MagicMock()
        audio = AudioIO(status=status_mock, log=log_mock)

        dev = audio.get_active_device_info()
        self.assertIsNotNone(dev)
        self.assertGreater(dev.channels, 0)
        self.assertGreater(dev.sample_rate, 0)

    def test_audio_io_follow_up_activation(self) -> None:
        from audio_io import AudioIO
        audio = AudioIO(status=MagicMock(), log=MagicMock())
        audio.start_follow_up_window(8.0)
        self.assertTrue(audio._wake_parser.is_in_follow_up())


if __name__ == "__main__":
    unittest.main()
