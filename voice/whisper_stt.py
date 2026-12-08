"""Local speech-to-text using faster-whisper with in-memory execution and domain priming."""
from __future__ import annotations

import io
import os
from typing import Optional, Union

import numpy as np


class WhisperTranscriber:
    """Encapsulates local faster-whisper speech recognition with int8 CPU compute."""

    DEFAULT_INITIAL_PROMPT = (
        "Jarvis, open CMD, Task Manager, Clock, Spotify, VS Code, files, folders, notepad, mute, volume, briefing."
    )

    def __init__(self, model_size: str = "tiny.en") -> None:
        self.model_size = model_size
        self._model = None
        self._initialized = False

    def is_available(self) -> bool:
        try:
            import faster_whisper
            return True
        except ImportError:
            return False

    def _ensure_model(self) -> bool:
        if self._initialized:
            return self._model is not None
        self._initialized = True
        try:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
            return True
        except Exception:
            self._model = None
            return False

    def transcribe_audio(
        self,
        audio_input: Union[np.ndarray, bytes, io.BytesIO],
        initial_prompt: Optional[str] = None,
        beam_size: int = 5,
    ) -> Optional[str]:
        """Transcribe in-memory audio array or bytes directly without disk I/O."""
        if not self._ensure_model() or not self._model:
            return None

        prompt = initial_prompt or self.DEFAULT_INITIAL_PROMPT
        try:
            if isinstance(audio_input, bytes):
                input_data = io.BytesIO(audio_input)
            else:
                input_data = audio_input

            segments, _ = self._model.transcribe(
                input_data,
                beam_size=beam_size,
                language="en",
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=400),
                condition_on_previous_text=False,
                initial_prompt=prompt,
            )
            text = " ".join(seg.text for seg in segments).strip()
            return text if text else None
        except Exception:
            return None

    def transcribe_wav_bytes(self, wav_data: bytes) -> Optional[str]:
        """Transcribe raw WAV bytes locally in memory."""
        return self.transcribe_audio(wav_data)
