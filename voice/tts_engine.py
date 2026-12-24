"""Unified TTS engine supporting neural Kokoro with SAPI and pyttsx3 fallbacks.

Provides instant barge-in audio interruption and sentence-by-sentence playback.
"""
from __future__ import annotations

import os
import queue
import threading
from pathlib import Path
from typing import Callable, Optional

from voice.text_cleaner import TextCleaner

# Ensure Windows audio session identity is present for SAPI
os.environ.setdefault("SESSIONNAME", "Console")


class TTSEngine:
    """Multi-backend TTS manager prioritizing neural Kokoro, then Windows SAPI, then pyttsx3."""

    def __init__(
        self,
        status_cb: Optional[Callable[[str], None]] = None,
        log_cb: Optional[Callable[[str], None]] = None,
        rate: int = 185,
        kokoro_model_path: Optional[Path] = None,
        kokoro_voices_path: Optional[Path] = None,
    ) -> None:
        self._status = status_cb or (lambda _s: None)
        self._log = log_cb or (lambda _m: None)
        self._rate = rate
        self._kokoro_model_path = kokoro_model_path
        self._kokoro_voices_path = kokoro_voices_path

        self._speech_queue: queue.Queue[str] = queue.Queue()
        self._muted_event = threading.Event()
        self._mute_lock = threading.Lock()
        self._speaking = threading.Event()
        self._stop_event = threading.Event()
        self._backend_name = "initializing"

        # Backend handles
        self._kokoro = None
        self._sapi = None
        self._pyttsx3 = None

        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()

    @property
    def backend_name(self) -> str:
        return self._backend_name

    @property
    def _muted(self) -> bool:
        return self._muted_event.is_set()

    @_muted.setter
    def _muted(self, value: bool) -> None:
        if value:
            self._muted_event.set()
        else:
            self._muted_event.clear()

    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def set_tone_pacing(self, tone: str) -> None:
        """Modulate TTS rate and cadence slightly to match emotional tone context."""
        sapi_base = max(-10, min(10, (self._rate - 175) // 10))
        rate_delta = 0
        if tone == "tired":
            rate_delta = -2
        elif tone == "stressed_or_stuck":
            rate_delta = -1
        elif tone == "upbeat_or_playful":
            rate_delta = 1

        if self._sapi:
            try:
                self._sapi.Rate = max(-10, min(10, sapi_base + rate_delta))
            except Exception:
                pass
        if self._pyttsx3:
            try:
                self._pyttsx3.setProperty("rate", max(100, self._rate + rate_delta * 10))
            except Exception:
                pass

    def speak(self, text: str) -> None:
        """Enqueue text for speech output after stripping visual artifacts."""
        if not text or self._muted:
            return
        cleaned = TextCleaner.clean_for_speech(text)
        if cleaned:
            self._speech_queue.put(cleaned)

    def speak_immediate_sentence(self, sentence: str) -> None:
        """Enqueue an already-chunked sentence for streaming playback."""
        if not sentence or self._muted:
            return
        cleaned = TextCleaner.clean_for_speech(sentence)
        if cleaned:
            self._speech_queue.put(cleaned)

    def interrupt(self) -> None:
        """Instantly purge queue and stop any audio currently playing (Barge-in hook)."""
        # 1. Clear speech queue
        while not self._speech_queue.empty():
            try:
                self._speech_queue.get_nowait()
            except Exception:
                break

        # 2. Halt sounddevice (Kokoro)
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass

        # 3. Halt Windows SAPI (Flag 2 = SVSFPurgeBeforeSpeak)
        if self._sapi:
            try:
                self._sapi.Speak("", 2)
            except Exception:
                pass

        # 4. Halt pyttsx3
        if self._pyttsx3:
            try:
                self._pyttsx3.stop()
            except Exception:
                pass

        self._speaking.clear()

    def toggle_mute(self) -> bool:
        with self._mute_lock:
            if self._muted_event.is_set():
                self._muted_event.clear()
                return False
            self._muted_event.set()
        self.interrupt()
        return True

    def _init_backends(self) -> None:
        """Initialize TTS backends with graceful hierarchical fallback."""
        # 1. Try neural Kokoro-ONNX if model and voices files exist
        if self._kokoro_model_path and self._kokoro_voices_path:
            if Path(self._kokoro_model_path).exists() and Path(self._kokoro_voices_path).exists():
                try:
                    from kokoro_onnx import Kokoro
                    self._kokoro = Kokoro(str(self._kokoro_model_path), str(self._kokoro_voices_path))
                    self._backend_name = "Neural Kokoro"
                    self._log(f"Speech output ready: Neural Kokoro ONNX.")
                    return
                except Exception as k_err:
                    self._log(f"Kokoro initialization notice ({k_err}); falling back to Windows SAPI.")

        # 2. Try native Windows SAPI
        try:
            import pythoncom
            pythoncom.CoInitialize()
        except Exception:
            pass

        try:
            import win32com.client
            sapi = win32com.client.Dispatch("SAPI.SpVoice")
            voices = sapi.GetVoices()
            if voices.Count > 0:
                sapi.Voice = voices.Item(0)
            sapi.Volume = 100
            sapi.Rate = max(-10, min(10, (self._rate - 175) // 10))
            self._sapi = sapi
            self._backend_name = "Windows SAPI (100% vol)"
            self._log("Speech output ready: Windows SAPI (Volume 100%).")
            return
        except Exception as sapi_err:
            self._log(f"Windows SAPI notice ({sapi_err}); falling back to pyttsx3.")

        # 3. Try pyttsx3
        try:
            import pyttsx3
            engine = pyttsx3.init()
            engine.setProperty("rate", self._rate)
            engine.setProperty("volume", 1.0)
            self._pyttsx3 = engine
            self._backend_name = "pyttsx3"
            self._log("Speech output ready: pyttsx3.")
            return
        except Exception as py_err:
            self._log(f"pyttsx3 init notice ({py_err}).")

        self._backend_name = "unavailable"
        self._log("Warning: No speech synthesis engine available.")

    def _worker_loop(self) -> None:
        """Background thread consumer for speech queue."""
        self._init_backends()

        while not self._stop_event.is_set():
            try:
                text = self._speech_queue.get(timeout=0.2)
            except queue.Empty:
                continue

            if not text or self._muted:
                continue

            spoken = False
            try:
                self._speaking.set()
                self._status("SPEAKING")

                # 1. Kokoro
                if self._kokoro:
                    try:
                        import sounddevice as sd
                        samples, sample_rate = self._kokoro.create(text, voice="af_sarah", speed=1.0, lang="en-us")
                        sd.play(samples, sample_rate)
                        sd.wait()
                        spoken = True
                    except Exception as k_speak_err:
                        self._log(f"Kokoro playback error ({k_speak_err}); attempting SAPI fallback.")

                # 2. Windows SAPI
                if not spoken and self._sapi:
                    try:
                        self._sapi.Speak(text, 0)
                        spoken = True
                    except Exception as s_err:
                        self._log(f"SAPI playback error: {s_err}")

                # 3. pyttsx3
                if not spoken and self._pyttsx3:
                    try:
                        self._pyttsx3.say(text)
                        self._pyttsx3.runAndWait()
                        spoken = True
                    except Exception as p_err:
                        self._log(f"pyttsx3 playback error: {p_err}")

                if not spoken:
                    self._status("TTS ERROR")
            finally:
                self._speaking.clear()
                self._status("IDLE")

    def shutdown(self) -> None:
        self._stop_event.set()
        self.interrupt()
        try:
            self._speech_queue.put_nowait("")
        except Exception:
            pass
        if hasattr(self, "_worker_thread") and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)
