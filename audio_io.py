"""Voice input and serial TTS output with neural Kokoro, SAPI fallback, barge-in, and follow-up window."""
from __future__ import annotations

import os
import threading
import time
from typing import Callable, Optional

import numpy as np

from config import SETTINGS
from voice.audio_capture import AudioCaptureEngine, AudioDeviceInfo
from voice.text_cleaner import TextCleaner
from voice.tts_engine import TTSEngine
from voice.wake_parser import WakeWordParser
from voice.whisper_stt import WhisperTranscriber

# Ensure SESSIONNAME is present before any COM/SAPI work.
os.environ.setdefault("SESSIONNAME", "Console")


class AudioIO:
    def __init__(
        self,
        status: Callable[[str], None],
        log: Callable[[str], None] | None = None,
        on_rms: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._status = status
        self._log = log or (lambda _message: None)
        self._tts = TTSEngine(
            status_cb=self._status,
            log_cb=self._log,
            rate=SETTINGS.tts_rate,
            kokoro_model_path=getattr(SETTINGS, "kokoro_model_path", None),
            kokoro_voices_path=getattr(SETTINGS, "kokoro_voices_path", None),
        )
        self._transcriber = WhisperTranscriber()
        self._wake_parser = WakeWordParser(
            wake_word=getattr(SETTINGS, "wake_word", "jarvis"),
            follow_up_timeout_s=getattr(SETTINGS, "follow_up_timeout_s", 8.0),
            log_cb=self._log,
        )
        self._capture = AudioCaptureEngine(
            device_index=getattr(SETTINGS, "microphone_index", None),
            target_sample_rate=16000,
            chunk_ms=30,
            pre_roll_ms=getattr(SETTINGS, "speech_pre_roll_ms", 400),
            pause_threshold_s=getattr(SETTINGS, "speech_pause_threshold_s", 1.4),
            max_utterance_s=getattr(SETTINGS, "speech_max_utterance_s", 15.0),
            energy_threshold=getattr(SETTINGS, "speech_energy_threshold", 0.012),
            dynamic_energy=True,
            on_rms=on_rms,
            is_tts_speaking=self.is_speaking,
            log_cb=self._log,
        )
        try:
            from voice.speaker_verification import get_speaker_verifier
            self._verifier = get_speaker_verifier()
        except Exception:
            self._verifier = None
        self._command_busy = threading.Event()

    @property
    def tts_backend(self) -> str:
        return self._tts.backend_name

    def is_speaking(self) -> bool:
        """Return True if TTS is currently producing audio."""
        return self._tts.is_speaking()

    def speak(self, text: str) -> None:
        """Speak entire response (or fallback text)."""
        self._tts.speak(text)

    def speak_sentence(self, sentence: str) -> None:
        """Immediately enqueue a single sentence for streaming TTS playback."""
        self._tts.speak_immediate_sentence(sentence)

    def interrupt(self) -> None:
        """Immediately purge queued speech and halt current audio playback (Barge-in)."""
        self._tts.interrupt()

    def toggle_mute(self) -> bool:
        return self._tts.toggle_mute()

    def set_command_busy(self, busy: bool) -> None:
        if busy:
            self._command_busy.set()
        else:
            self._command_busy.clear()

    def set_tone_pacing(self, tone: str) -> None:
        """Adjust speech cadence to reflect user tone state."""
        self._tts.set_tone_pacing(tone)

    def start_follow_up_window(self, duration_s: float | None = None) -> None:
        """Keep listening window open after speaking so user can chat without repeating 'Jarvis'."""
        self._wake_parser.start_follow_up(duration_s)

    def get_active_device_info(self) -> AudioDeviceInfo:
        """Return active microphone hardware configuration."""
        return self._capture.device_info

    def get_live_rms(self) -> float:
        """Return the current normalized microphone RMS input level (0.0 to 1.0)."""
        return self._capture.get_live_rms()

    def set_rms_callback(self, callback: Callable[[float], None]) -> None:
        """Connect live microphone RMS levels to external visualizer."""
        self._capture.on_rms = callback

    def listen_once(self) -> Optional[str]:
        """Capture a single utterance on demand (e.g. via Push-To-Talk)."""
        try:
            self._status("LISTENING")
            audio_data = self._capture.record_utterance(timeout_s=5.0)
            if audio_data is None:
                self._status("IDLE")
                return None

            self._status("THINKING")
            phrase = None

            # 1. Try local Whisper transcription
            if self._transcriber.is_available():
                try:
                    phrase = self._transcriber.transcribe_audio(audio_data)
                except Exception:
                    phrase = None

            # 2. Fallback to speech_recognition if needed
            if not phrase:
                try:
                    import speech_recognition as sr
                    recognizer = sr.Recognizer()
                    # Convert float32 [-1, 1] to 16-bit PCM bytes
                    pcm16 = (np.clip(audio_data, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                    audio_source = sr.AudioData(pcm16, 16000, 2)
                    phrase = recognizer.recognize_google(audio_source)
                except Exception:
                    phrase = None

            if phrase:
                self._log(f"Heard (Push-to-Talk): '{phrase}'")
            return phrase
        except Exception as exc:
            self._status(f"Voice unavailable ({exc}); check microphone.")
            self._log(f"Voice input error: {exc}")
            return None

    def listen_continuously(self, on_command: Callable[[str], None], stop: threading.Event) -> None:
        """Continuously listen for wake-word, process follow-ups, and execute speech commands."""
        try:
            if not self._capture.start():
                self._status("Microphone stream failed to open.")
                return

            dev_info = self._capture.device_info
            self._log(f"Microphone active: '{dev_info.name}' ({int(dev_info.sample_rate)} Hz, {dev_info.channels} ch). Awaiting '{SETTINGS.wake_word}'.")
            self._status("LISTENING")

            while not stop.is_set():
                if self._command_busy.is_set():
                    stop.wait(0.1)
                    continue

                # TTS Lockout: If J.A.R.V.I.S. is speaking, sleep briefly to prevent self-echo
                if self.is_speaking():
                    stop.wait(0.1)
                    continue

                # Record next speech utterance with adaptive endpointing
                audio_data = self._capture.record_utterance(stop_event=stop, timeout_s=1.0)
                if audio_data is None:
                    continue

                # Secondary check: if speech began while J.A.R.V.I.S. was speaking, ignore echo
                if self.is_speaking():
                    continue

                # Transcribe speech buffer locally with faster-whisper
                phrase = None
                if self._transcriber.is_available():
                    try:
                        phrase = self._transcriber.transcribe_audio(audio_data)
                    except Exception as trans_err:
                        self._log(f"Whisper transcription error: {trans_err}")
                        phrase = None

                # Fallback to speech_recognition Google service if Whisper produces empty result
                if not phrase:
                    try:
                        import speech_recognition as sr
                        recognizer = sr.Recognizer()
                        pcm16 = (np.clip(audio_data, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                        audio_source = sr.AudioData(pcm16, 16000, 2)
                        phrase = recognizer.recognize_google(audio_source).strip()
                    except Exception:
                        phrase = None

                if not phrase:
                    continue

                self._log(f"Heard (Raw): '{phrase}'")

                # Parse transcript for wake word or active follow-up conversation
                matched, command, enter_follow_up = self._wake_parser.parse(phrase)
                if matched:
                    if getattr(self, "_verifier", None) and self._verifier.enabled:
                        try:
                            pcm16 = (np.clip(audio_data, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
                            verified, score, v_msg = self._verifier.verify(pcm16)
                            if not verified:
                                self._log(f"Voice Lock rejected: {v_msg}")
                                continue
                        except Exception as v_err:
                            self._log(f"Voice Lock warning: {v_err}")
                    if command:
                        self._log(f"Wake command dispatched: '{command}'")
                        self._status("THINKING")
                        on_command(command)
                    else:
                        # Wake word only (e.g. "Jarvis") -> activate follow-up and respond
                        self.start_follow_up_window(10.0)
                        self._log("Wake word acknowledged. Listening for command...")
                        self.speak("Yes, sir?")

                if not stop.is_set() and not self._command_busy.is_set():
                    self._status("LISTENING")

        except Exception as exc:
            message = f"Voice unavailable ({exc}); check Windows microphone access."
            self._status(message)
            self._log(message)
        finally:
            self._capture.stop()
