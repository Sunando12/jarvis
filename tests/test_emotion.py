"""Unit tests for emotional intelligence, tone detection, persona adaptation, and anti-cringe guardrails."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from emotion.anti_cringe import AntiCringeGuard, ANTI_CRINGE_GUIDELINES
from emotion.persona_adapter import PersonaAdapter
from emotion.tone_detector import ToneDetector, ToneState, UserTone
from memory_store import LocalMemory
from voice.text_cleaner import TextCleaner
from voice.tts_engine import TTSEngine


class TestToneDetector(unittest.TestCase):
    """Verify affect and conversational tone context classification."""

    def setUp(self) -> None:
        self.detector = ToneDetector()

    def test_detect_stressed_or_stuck(self) -> None:
        queries = [
            "Why isn't this code working???",
            "I am completely stuck on this traceback error",
            "This script keeps failing and crashing!",
            "I'm so frustrated with this bug",
            "Deadline is in two hours and it's broken!?!",
        ]
        for q in queries:
            state = self.detector.detect(q)
            self.assertEqual(state.tone, UserTone.STRESSED_OR_STUCK.value, f"Failed for: {q}")
            self.assertTrue(len(state.cues) > 0)

    def test_detect_tired_or_fatigued(self) -> None:
        queries = [
            "I am exhausted after a long day",
            "Feeling so sleepy right now",
            "I can't keep my eyes open",
            "Dealing with burnout and a headache",
        ]
        for q in queries:
            state = self.detector.detect(q)
            self.assertEqual(state.tone, UserTone.TIRED.value, f"Failed for: {q}")

    def test_late_night_low_energy_detection(self) -> None:
        # Mock 2:30 AM
        late_night = datetime(2026, 11, 26, 2, 30, 0)
        state = self.detector.detect("hey jarvis", now=late_night)
        self.assertEqual(state.tone, UserTone.TIRED.value)
        self.assertTrue(state.is_late_night)

    def test_detect_upbeat_or_playful(self) -> None:
        queries = [
            "Finally worked! Awesome!",
            "We did it! All tests passed!",
            "Haha that is brilliant, lol",
            "Awesome job Jarvis, celebration time!",
        ]
        for q in queries:
            state = self.detector.detect(q)
            self.assertEqual(state.tone, UserTone.UPBEAT_OR_PLAYFUL.value, f"Failed for: {q}")

    def test_detect_focused_in_coding_mode(self) -> None:
        state = self.detector.detect("create a binary search tree", current_mode="coding")
        self.assertEqual(state.tone, UserTone.FOCUSED.value)

    def test_detect_neutral_baseline(self) -> None:
        queries = [
            "What is the population of Tokyo?",
            "What is photosynthesis?",
            "Tell me about the history of mathematics",
        ]
        midday = datetime(2026, 11, 26, 14, 0, 0)
        for q in queries:
            state = self.detector.detect(q, now=midday)
            self.assertEqual(state.tone, UserTone.NEUTRAL.value, f"Failed for: {q}")


class TestPersonaAdapter(unittest.TestCase):
    """Verify calibrated prompt guidance based on detected tone."""

    def setUp(self) -> None:
        self.adapter = PersonaAdapter()

    def test_stressed_guidance_calms_and_structures(self) -> None:
        state = ToneState(tone=UserTone.STRESSED_OR_STUCK.value, confidence=0.9)
        guidance = self.adapter.get_tone_guidance(state)
        self.assertIn("calming", guidance.lower())
        self.assertIn("actionable", guidance.lower())

    def test_tired_guidance_keeps_brief(self) -> None:
        state = ToneState(tone=UserTone.TIRED.value, confidence=0.9)
        guidance = self.adapter.get_tone_guidance(state)
        self.assertIn("gentle", guidance.lower())
        self.assertIn("concise", guidance.lower())

    def test_upbeat_guidance_matches_energy(self) -> None:
        state = ToneState(tone=UserTone.UPBEAT_OR_PLAYFUL.value, confidence=0.9)
        guidance = self.adapter.get_tone_guidance(state)
        self.assertIn("witty", guidance.lower())
        self.assertIn("warmth", guidance.lower())

    def test_combine_guidance_includes_anti_cringe(self) -> None:
        state = ToneState(tone=UserTone.STRESSED_OR_STUCK.value, confidence=0.9)
        combined = self.adapter.combine_guidance(mode_addon="Active mode is coding.", tone_state=state)
        self.assertIn("[Mode Guidance]", combined)
        self.assertIn("[Tone Calibration]", combined)
        self.assertIn("NEVER claim biological human sensations", combined)


class TestAntiCringeGuard(unittest.TestCase):
    """Verify that stage directions and theatrical roleplay markers are filtered."""

    def test_strip_stage_directions(self) -> None:
        raw = "I understand the issue. *sighs softly* Let's take a look at line 42."
        cleaned = AntiCringeGuard.sanitize(raw)
        self.assertEqual(cleaned, "I understand the issue. Let's take a look at line 42.")

    def test_strip_bracketed_stage_directions(self) -> None:
        raw = "[empathetically] That must be tough. Here is the fix."
        cleaned = AntiCringeGuard.sanitize(raw)
        self.assertEqual(cleaned, "That must be tough. Here is the fix.")

    def test_text_cleaner_strips_stage_directions(self) -> None:
        raw = "Certainly, sir. *chuckles warmly* Opening the browser now."
        cleaned = TextCleaner.clean_for_speech(raw)
        self.assertNotIn("chuckle", cleaned.lower())
        self.assertIn("Opening the browser now", cleaned)


class TestMemoryToneContinuity(unittest.TestCase):
    """Verify session tone tracking in memory store."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "test_memory.sqlite3"
        self.memory = LocalMemory(self.db)

    def tearDown(self) -> None:
        self.memory.close()
        self.tmp.cleanup()

    def test_session_tone_persistence(self) -> None:
        self.memory.set_session_tone("stressed_or_stuck")
        self.assertEqual(self.memory.get_session_tone(), "stressed_or_stuck")

        ctx = self.memory.build_persona_context(chat_turn_limit=4)
        self.assertIn("Current Tone Context: stressed_or_stuck", ctx)


class TestTTSPacingModulation(unittest.TestCase):
    """Verify TTS engine pace modulation without runtime errors."""

    def test_set_tone_pacing_runs_cleanly(self) -> None:
        tts = TTSEngine(rate=185)
        for tone in ("tired", "stressed_or_stuck", "upbeat_or_playful", "focused", "neutral"):
            tts.set_tone_pacing(tone)
        tts.shutdown()


if __name__ == "__main__":
    unittest.main()
