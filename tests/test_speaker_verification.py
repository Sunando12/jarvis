"""Unit tests for offline Speaker Verification & Voice Lock."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from intent_router import IntentRouter
from voice.speaker_verification import (
    SpeakerVerifier,
    _compute_audio_features,
    _cosine_similarity,
)


class TestSpeakerVerification(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.profiles_dir = Path(self.temp_dir.name)
        self.verifier = SpeakerVerifier(profiles_dir=self.profiles_dir, threshold=0.70, enabled=True)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _generate_synthetic_pcm(self, freq: float = 440.0, duration_s: float = 0.5) -> bytes:
        import math
        rate = 16000
        sample_count = int(rate * duration_s)
        samples = []
        for i in range(sample_count):
            val = int(30000.0 * math.sin(2.0 * math.pi * freq * (i / rate)))
            samples.append(val.to_bytes(2, byteorder="little", signed=True))
        return b"".join(samples)

    def test_feature_extraction_dimensions(self) -> None:
        raw_pcm = self._generate_synthetic_pcm(440.0)
        features = _compute_audio_features(raw_pcm)
        self.assertEqual(len(features), 32)
        # Verify unit normalization
        mag = sum(f * f for f in features)
        self.assertAlmostEqual(mag, 1.0, places=3)

    def test_cosine_similarity_computation(self) -> None:
        v1 = [1.0, 0.0, 0.0]
        v2 = [1.0, 0.0, 0.0]
        self.assertAlmostEqual(_cosine_similarity(v1, v2), 1.0)

        v3 = [0.0, 1.0, 0.0]
        self.assertAlmostEqual(_cosine_similarity(v1, v3), 0.0)

    def test_enroll_and_verify_matching_speaker(self) -> None:
        master_audio = self._generate_synthetic_pcm(440.0)
        enrolled = self.verifier.enroll("master", master_audio)
        self.assertTrue(enrolled)

        # Verification with identical audio should pass with high score
        verified, score, msg = self.verifier.verify(master_audio, "master")
        self.assertTrue(verified)
        self.assertGreaterEqual(score, 0.70)
        self.assertIn("verified", msg.lower())

    def test_verify_rejects_divergent_audio(self) -> None:
        master_audio = self._generate_synthetic_pcm(200.0)
        impostor_audio = self._generate_synthetic_pcm(3500.0)

        self.verifier.enroll("master", master_audio)
        verified, score, msg = self.verifier.verify(impostor_audio, "master")
        self.assertFalse(verified)
        self.assertIn("mismatch", msg.lower())

    def test_voice_lock_disabled_permits_all(self) -> None:
        self.verifier.set_enabled(False)
        random_audio = self._generate_synthetic_pcm(1000.0)
        verified, score, msg = self.verifier.verify(random_audio, "master")
        self.assertTrue(verified)
        self.assertEqual(score, 1.0)
        self.assertIn("disabled", msg.lower())

    def test_intent_routing_voice_lock(self) -> None:
        router = IntentRouter()
        queries = [
            ("enable voice lock", "set_voice_lock", True),
            ("disable voice lock", "set_voice_lock", False),
            ("voice lock status", "query_voice_lock", None),
            ("toggle voice lock", "toggle_voice_lock", None),
        ]
        for q, expected_intent, expected_arg in queries:
            routed = router.route(q)
            self.assertEqual(routed.name, expected_intent, f"Failed for {q}")
            if expected_arg is not None:
                self.assertEqual(routed.arguments.get("enabled"), expected_arg)


if __name__ == "__main__":
    unittest.main()
