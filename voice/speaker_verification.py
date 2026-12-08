"""Local Speaker Verification & Voice Lock for J.A.R.V.I.S.

Provides offline speaker profile enrollment and cosine similarity verification
to gate unauthorized voice commands behind an optional VOICE_LOCK toggle.
"""
from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from config import SETTINGS

logger = logging.getLogger("jarvis.voice.speaker_verification")


def _compute_audio_features(raw_pcm: bytes, sample_rate: int = 16000) -> List[float]:
    """Compute normalized acoustic spectral frequency energy features from raw 16-bit PCM mono audio."""
    if not raw_pcm:
        return [0.0] * 32

    try:
        import numpy as np
        samples = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0
        if len(samples) < 32:
            return [0.0] * 32

        # Fast Fourier Transform for spectral frequency distribution
        fft_mags = np.abs(np.fft.rfft(samples))
        bin_count = 32
        chunk_size = max(1, len(fft_mags) // bin_count)
        features: List[float] = []
        for i in range(bin_count):
            band = fft_mags[i * chunk_size : (i + 1) * chunk_size]
            band_energy = float(np.sum(band * band)) if len(band) > 0 else 0.0
            features.append(math.log1p(band_energy))

        # Normalize vector
        vec = np.array(features, dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-6:
            return (vec / norm).tolist()
        return [0.0] * bin_count
    except Exception:
        # Fallback pure-Python energy binning
        step = 2
        samples_py = [float(int.from_bytes(raw_pcm[i:i+2], "little", signed=True)) / 32768.0 for i in range(0, len(raw_pcm) - 1, step)]
        if not samples_py:
            return [0.0] * 32
        bin_count = 32
        chunk = max(1, len(samples_py) // bin_count)
        f_list = [sum(abs(x) for x in samples_py[b*chunk:(b+1)*chunk]) for b in range(bin_count)]
        mag = math.sqrt(sum(x*x for x in f_list))
        return [x/mag for x in f_list] if mag > 1e-6 else [0.0] * bin_count


def _cosine_similarity(vec1: List[float], vec2: List[float]) -> float:
    """Compute cosine similarity between two normalized feature vectors."""
    if not vec1 or not vec2 or len(vec1) != len(vec2):
        return 0.0
    dot_product = sum(a * b for a, b in zip(vec1, vec2))
    norm1 = math.sqrt(sum(a * a for a in vec1))
    norm2 = math.sqrt(sum(b * b for b in vec2))
    if norm1 < 1e-6 or norm2 < 1e-6:
        return 0.0
    return float(dot_product / (norm1 * norm2))


class SpeakerVerifier:
    """Speaker verification engine with local profile enrollment and cosine similarity gating."""

    def __init__(
        self,
        profiles_dir: Optional[Path] = None,
        threshold: float = 0.72,
        enabled: Optional[bool] = None,
    ) -> None:
        self.profiles_dir = profiles_dir or getattr(SETTINGS, "voice_profiles_dir", Path("voice/profiles"))
        self.threshold = threshold
        self.enabled = enabled if enabled is not None else getattr(SETTINGS, "voice_lock_enabled", False)
        self._profiles: Dict[str, List[float]] = {}
        self._load_profiles()

    def set_enabled(self, enabled: bool) -> None:
        """Dynamically toggle Voice Lock on or off."""
        self.enabled = bool(enabled)
        logger.info(f"Speaker verification voice lock set to: {'ENABLED' if self.enabled else 'DISABLED'}")

    def _load_profiles(self) -> None:
        """Load enrolled profiles from JSON storage."""
        try:
            self.profiles_dir.mkdir(parents=True, exist_ok=True)
            for p_file in self.profiles_dir.glob("*.json"):
                try:
                    with open(p_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        name = data.get("name", p_file.stem)
                        embedding = data.get("embedding", [])
                        if embedding:
                            self._profiles[name] = embedding
                except Exception as exc:
                    logger.warning(f"Failed to load speaker profile from {p_file.name}: {exc}")
        except Exception as exc:
            logger.warning(f"Could not initialize profiles directory: {exc}")

    def enroll(self, name: str, audio_data: bytes) -> bool:
        """Enroll an authorized speaker profile from recorded audio samples."""
        try:
            features = _compute_audio_features(audio_data)
            if not any(f > 0.0 for f in features):
                logger.warning(f"Cannot enroll speaker '{name}': Audio signal too weak or empty.")
                return False

            self._profiles[name] = features
            self.profiles_dir.mkdir(parents=True, exist_ok=True)
            profile_path = self.profiles_dir / f"{name}.json"
            with open(profile_path, "w", encoding="utf-8") as f:
                json.dump({"name": name, "embedding": features}, f, indent=2)

            logger.info(f"Successfully enrolled speaker profile: '{name}'")
            return True
        except Exception as exc:
            logger.error(f"Failed to enroll speaker profile '{name}': {exc}")
            return False

    def verify(self, audio_data: bytes, speaker_name: str = "master") -> Tuple[bool, float, str]:
        """Verify whether the incoming audio matches the enrolled speaker profile.

        Returns:
            (is_verified, score, message)
        """
        # If voice lock is disabled, permit all speakers
        if not self.enabled:
            return True, 1.0, "Voice Lock disabled; audio permitted."

        try:
            target_profile = self._profiles.get(speaker_name)
            if not target_profile:
                # If no master profile enrolled yet, degrade safely and log advisory
                msg = f"Voice Lock active, but no profile enrolled for '{speaker_name}'. Audio permitted (provisional)."
                logger.warning(msg)
                return True, 1.0, msg

            incoming_features = _compute_audio_features(audio_data)
            score = _cosine_similarity(incoming_features, target_profile)

            if score >= self.threshold:
                return True, score, f"Speaker verified ({score:.2f} >= {self.threshold:.2f})."
            else:
                msg = f"Voice Lock: Speaker mismatch ({score:.2f} < {self.threshold:.2f}). Command ignored."
                logger.warning(msg)
                return False, score, msg

        except Exception as exc:
            # Resilient fallback: never crash audio pipeline on internal calculation error
            logger.error(f"Speaker verification exception: {exc}")
            return True, 1.0, f"Speaker verification bypassed due to error: {exc}"


_GLOBAL_SPEAKER_VERIFIER: Optional[SpeakerVerifier] = None


def get_speaker_verifier() -> SpeakerVerifier:
    """Return singleton SpeakerVerifier instance."""
    global _GLOBAL_SPEAKER_VERIFIER
    if _GLOBAL_SPEAKER_VERIFIER is None:
        _GLOBAL_SPEAKER_VERIFIER = SpeakerVerifier()
    return _GLOBAL_SPEAKER_VERIFIER
