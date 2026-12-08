"""Robust, low-latency audio capture engine for J.A.R.V.I.S.

Provides:
- Active Windows default microphone resolution with fallback discovery
- Clean mono downmixing and polyphase resampling to 16,000 Hz float32
- Pre-roll ring buffer (300-500 ms) so initial syllables ("Jar-") are never clipped
- Adaptive voice activity detection (VAD) with configurable trailing silence endpointing
- Max utterance duration safety cap (prevents hung recordings)
- Real-time RMS level callback for HUD waveform visualizer
- TTS echo lockout suppression (prevents J.A.R.V.I.S. from hearing its own voice)
"""
from __future__ import annotations

import collections
import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Deque, List, Optional, Tuple

import numpy as np
import scipy.signal as signal
import sounddevice as sd


@dataclass
class AudioDeviceInfo:
    index: Optional[int]
    name: str
    channels: int
    sample_rate: float
    is_default: bool
    hostapi_name: str = ""


class AudioCaptureEngine:
    """Manages audio input streaming, buffering, endpointing, and volume metering."""

    def __init__(
        self,
        device_index: Optional[int] = None,
        target_sample_rate: int = 16000,
        chunk_ms: int = 30,
        pre_roll_ms: int = 400,
        pause_threshold_s: float = 1.4,
        max_utterance_s: float = 15.0,
        energy_threshold: float = 0.012,
        dynamic_energy: bool = True,
        on_rms: Optional[Callable[[float], None]] = None,
        is_tts_speaking: Optional[Callable[[], bool]] = None,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.device_index = device_index
        self.target_sample_rate = target_sample_rate
        self.chunk_ms = chunk_ms
        self.pre_roll_ms = pre_roll_ms
        self.pause_threshold_s = pause_threshold_s
        self.max_utterance_s = max_utterance_s
        self.base_energy_threshold = energy_threshold
        self.dynamic_energy = dynamic_energy
        self.on_rms = on_rms
        self.is_tts_speaking = is_tts_speaking or (lambda: False)
        self.log = log_cb or (lambda _: None)

        self.device_info = self.find_best_input_device(device_index)
        self._running = False
        self._stream: Optional[sd.InputStream] = None
        self._lock = threading.Lock()

        # Noise floor tracking
        self.noise_floor = energy_threshold * 0.5
        self.current_energy_threshold = energy_threshold

        # TTS lockout tracking
        self._tts_lockout_until = 0.0
        self._last_tts_speaking = False

        # Live RMS level (0.0 to 1.0)
        self._live_rms = 0.0

        # Resampling parameters
        self._calc_resample_params()

        # Pre-roll ring buffer
        pre_roll_chunks = max(4, int(self.pre_roll_ms / self.chunk_ms))
        self._pre_roll_buffer: Deque[np.ndarray] = collections.deque(maxlen=pre_roll_chunks)

        # Audio queue for endpointing
        self._audio_queue: collections.deque[np.ndarray] = collections.deque()

    def _calc_resample_params(self) -> None:
        """Calculate integer ratios for polyphase resampling."""
        self.native_rate = int(self.device_info.sample_rate)
        if self.native_rate != self.target_sample_rate:
            gcd = math.gcd(self.target_sample_rate, self.native_rate)
            self._up = self.target_sample_rate // gcd
            self._down = self.native_rate // gcd
        else:
            self._up = 1
            self._down = 1

        self.chunk_frames = int(self.native_rate * (self.chunk_ms / 1000.0))

    @staticmethod
    def query_available_devices() -> List[AudioDeviceInfo]:
        """List all valid audio input devices."""
        devices: List[AudioDeviceInfo] = []
        try:
            apis = sd.query_hostapis()
            default_in = sd.default.device[0]
            for idx, d in enumerate(sd.query_devices()):
                if d.get("max_input_channels", 0) > 0:
                    api_idx = d.get("hostapi", 0)
                    api_name = apis[api_idx].get("name", "") if api_idx < len(apis) else ""
                    devices.append(
                        AudioDeviceInfo(
                            index=idx,
                            name=d.get("name", f"Device {idx}"),
                            channels=int(d.get("max_input_channels", 1)),
                            sample_rate=float(d.get("default_samplerate", 16000.0)),
                            is_default=(idx == default_in),
                            hostapi_name=api_name,
                        )
                    )
        except Exception:
            pass
        return devices

    def find_best_input_device(self, preferred_index: Optional[int] = None) -> AudioDeviceInfo:
        """Resolve active default or user-configured recording device with safe fallback."""
        devices = self.query_available_devices()
        if not devices:
            # Fallback dummy device info
            return AudioDeviceInfo(index=None, name="Default Windows Input", channels=1, sample_rate=16000.0, is_default=True)

        if preferred_index is not None:
            for d in devices:
                if d.index == preferred_index:
                    return d

        # Check default device
        for d in devices:
            if d.is_default:
                return d

        # Search for microphone or array
        for d in devices:
            if "microphone" in d.name.lower() or "mic" in d.name.lower():
                return d

        return devices[0]

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info: dict, status: sd.CallbackFlags) -> None:
        """Stream callback running on high-priority audio thread."""
        if status and status.input_overflow:
            pass

        # 1. Check TTS playback and lockout
        now = time.monotonic()
        is_speaking = self.is_tts_speaking()
        if is_speaking:
            self._last_tts_speaking = True
            self._tts_lockout_until = now + 0.40  # 400ms echo cooldown
            self._live_rms = 0.0
            if self.on_rms:
                self.on_rms(0.0)
            return

        if self._last_tts_speaking:
            if now < self._tts_lockout_until:
                self._live_rms = 0.0
                if self.on_rms:
                    self.on_rms(0.0)
                return
            else:
                self._last_tts_speaking = False

        # 2. Downmix multichannel to mono
        if indata.ndim > 1 and indata.shape[1] > 1:
            mono = np.mean(indata, axis=1, dtype=np.float32)
        else:
            mono = indata.flatten().astype(np.float32)

        # 3. Resample to target 16,000 Hz if needed
        if self._up != self._down:
            try:
                resampled = signal.resample_poly(mono, self._up, self._down).astype(np.float32)
            except Exception:
                resampled = mono
        else:
            resampled = mono

        # 4. Measure RMS level
        rms = float(np.sqrt(np.mean(np.square(resampled)))) if len(resampled) > 0 else 0.0
        self._live_rms = min(1.0, rms * 12.0)
        if self.on_rms:
            try:
                self.on_rms(self._live_rms)
            except Exception:
                pass

        # 5. Adapt noise floor
        if self.dynamic_energy:
            if rms < self.current_energy_threshold:
                self.noise_floor = 0.96 * self.noise_floor + 0.04 * rms
                self.current_energy_threshold = max(self.base_energy_threshold, self.noise_floor * 2.8)

        with self._lock:
            self._pre_roll_buffer.append(resampled)
            self._audio_queue.append(resampled)

    def start(self) -> bool:
        """Open and start microphone stream."""
        if self._running:
            return True

        self.device_info = self.find_best_input_device(self.device_index)
        channels = min(self.device_info.channels, 2)  # Cap capture request at stereo for stability
        sample_rate = int(self.device_info.sample_rate)

        # First attempt: Try target 16000 Hz mono directly
        stream_opened = False
        try:
            sd.check_input_settings(device=self.device_info.index, samplerate=self.target_sample_rate, channels=1)
            self._stream = sd.InputStream(
                device=self.device_info.index,
                channels=1,
                samplerate=self.target_sample_rate,
                blocksize=int(self.target_sample_rate * (self.chunk_ms / 1000.0)),
                dtype="float32",
                callback=self._audio_callback,
            )
            self.native_rate = self.target_sample_rate
            self._up = 1
            self._down = 1
            stream_opened = True
            self.log(f"Microphone stream opened directly at 16,000 Hz on '{self.device_info.name}'")
        except Exception:
            pass

        # Fallback: Native device rate and channels with polyphase resampling
        if not stream_opened:
            try:
                self._calc_resample_params()
                self._stream = sd.InputStream(
                    device=self.device_info.index,
                    channels=channels,
                    samplerate=sample_rate,
                    blocksize=self.chunk_frames,
                    dtype="float32",
                    callback=self._audio_callback,
                )
                stream_opened = True
                self.log(f"Microphone stream opened at native {sample_rate} Hz ({channels} ch) with 16 kHz resampler on '{self.device_info.name}'")
            except Exception as exc:
                self.log(f"Failed to open audio input stream on '{self.device_info.name}': {exc}")
                return False

        try:
            self._stream.start()
            self._running = True
            return True
        except Exception as exc:
            self.log(f"Error starting audio stream: {exc}")
            return False

    def stop(self) -> None:
        """Halt and release audio stream."""
        self._running = False
        if self._stream:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self._live_rms = 0.0
        if self.on_rms:
            try:
                self.on_rms(0.0)
            except Exception:
                pass

    def get_live_rms(self) -> float:
        """Return the latest normalized RMS level (0.0 to 1.0)."""
        return self._live_rms

    def record_utterance(
        self,
        stop_event: Optional[threading.Event] = None,
        timeout_s: float = 1.0,
    ) -> Optional[np.ndarray]:
        """Listen and return a complete spoken utterance buffer as 16kHz float32 audio.

        Returns None if timeout expires before speech onset, or if stop_event is set.
        """
        if not self._running:
            if not self.start():
                return None

        # Wait for speech onset
        start_time = time.monotonic()
        in_speech = False
        speech_chunks: List[np.ndarray] = []
        silence_start: Optional[float] = None
        utterance_start_time = 0.0

        while self._running:
            if stop_event and stop_event.is_set():
                return None

            now = time.monotonic()
            if not in_speech and (now - start_time) > timeout_s:
                return None

            # Pull next audio chunk
            chunk = None
            with self._lock:
                if self._audio_queue:
                    chunk = self._audio_queue.popleft()

            if chunk is None:
                time.sleep(0.015)
                continue

            chunk_energy = float(np.sqrt(np.mean(np.square(chunk))))

            if not in_speech:
                if chunk_energy > self.current_energy_threshold:
                    in_speech = True
                    utterance_start_time = now
                    # Prepend pre-roll ring buffer so initial syllables are intact!
                    with self._lock:
                        speech_chunks.extend(list(self._pre_roll_buffer))
                    speech_chunks.append(chunk)
                    silence_start = None
            else:
                speech_chunks.append(chunk)

                # Cap max utterance length
                if (now - utterance_start_time) >= self.max_utterance_s:
                    break

                # Track trailing silence for clean endpointing
                if chunk_energy <= self.current_energy_threshold:
                    if silence_start is None:
                        silence_start = now
                    elif (now - silence_start) >= self.pause_threshold_s:
                        # End-of-speech silence achieved!
                        break
                else:
                    silence_start = None

        if in_speech and len(speech_chunks) > 4:
            return np.concatenate(speech_chunks).astype(np.float32)

        return None
