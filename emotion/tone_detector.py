"""Lightweight affect and conversational context detection for J.A.R.V.I.S.

Detects conversational tone cues (stressed/stuck, tired, upbeat/playful, focused, neutral)
strictly for conversational pacing and calibration—never for clinical or forced diagnoses.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, List, Optional


class UserTone(str, Enum):
    NEUTRAL = "neutral"
    STRESSED_OR_STUCK = "stressed_or_stuck"
    TIRED = "tired"
    UPBEAT_OR_PLAYFUL = "upbeat_or_playful"
    FOCUSED = "focused"


@dataclass(frozen=True)
class ToneState:
    tone: str
    confidence: float
    cues: List[str] = field(default_factory=list)
    is_late_night: bool = False

    @property
    def is_stressed(self) -> bool:
        return self.tone == UserTone.STRESSED_OR_STUCK.value

    @property
    def is_tired(self) -> bool:
        return self.tone == UserTone.TIRED.value

    @property
    def is_upbeat(self) -> bool:
        return self.tone == UserTone.UPBEAT_OR_PLAYFUL.value

    @property
    def is_focused(self) -> bool:
        return self.tone == UserTone.FOCUSED.value


class ToneDetector:
    """Non-intrusive detector of subtle conversational cues and tone context."""

    _STRESSED_RE = re.compile(
        r"\b(stuck|error|errors|broken|failing|failed|crash|crashes|bug|bugs|"
        r"why (isn't|isnt|won't|wont|doesn't|doesnt)|can't figure|cant figure|"
        r"frustrated|frustrating|annoying|deadline|urgent|panicking|panic|"
        r"stressed|pulling my hair|tearing my hair|driving me crazy)\b",
        re.IGNORECASE,
    )

    _TIRED_RE = re.compile(
        r"\b(tired|exhausted|sleepy|drained|can't keep my eyes|cant keep my eyes|"
        r"long day|going to bed|headache|burnout|burned out|fatigue|worn out)\b",
        re.IGNORECASE,
    )

    _UPBEAT_RE = re.compile(
        r"\b(finally (worked|fixed|passed)|awesome|yay|hurray|hooray|haha|lol|"
        r"lmao|amazing|great job|brilliant|we did it|celebrate|so happy|"
        r"fantastic|let's go|lets go|hell yeah|nailed it)\b",
        re.IGNORECASE,
    )

    _EXCLAMATION_RE = re.compile(r"(\?{2,}|!{2,}|\?!|\!\?)")

    def detect(
        self,
        text: str,
        current_mode: str = "default",
        recent_history: Optional[List[dict[str, Any]]] = None,
        now: Optional[datetime] = None,
    ) -> ToneState:
        """Classify user conversational context into a grounded ToneState."""
        current_time = now or datetime.now()
        hour = current_time.hour
        is_late_night = (hour >= 23 or hour < 5)

        normalized = text.strip()
        lowered = normalized.lower()
        cues: List[str] = []

        # 1. Check for Upbeat / Playful / Celebratory / Resolution First
        upbeat_matches = self._UPBEAT_RE.findall(lowered)
        if upbeat_matches:
            cues.extend([m if isinstance(m, str) else m[0] for m in upbeat_matches])
            return ToneState(
                tone=UserTone.UPBEAT_OR_PLAYFUL.value,
                confidence=0.90,
                cues=cues,
                is_late_night=is_late_night,
            )

        # 2. Check for Stress or Technical Friction
        stressed_matches = self._STRESSED_RE.findall(lowered)
        has_intense_punct = bool(self._EXCLAMATION_RE.search(normalized))
        if stressed_matches or (has_intense_punct and any(w in lowered for w in ("why", "how", "what", "not"))):
            matched_words = [m if isinstance(m, str) else m[0] for m in stressed_matches]
            cues.extend(matched_words)
            if has_intense_punct:
                cues.append("punctuation_intensity")
            return ToneState(
                tone=UserTone.STRESSED_OR_STUCK.value,
                confidence=0.88,
                cues=cues,
                is_late_night=is_late_night,
            )

        # 3. Check for Fatigue / Late-Night Weariness
        tired_matches = self._TIRED_RE.findall(lowered)
        if tired_matches:
            cues.extend([m if isinstance(m, str) else m[0] for m in tired_matches])
            return ToneState(
                tone=UserTone.TIRED.value,
                confidence=0.85,
                cues=cues,
                is_late_night=is_late_night,
            )

        if is_late_night and len(lowered.split()) <= 4 and any(g in lowered for g in ("hello", "hey", "hi", "still up", "you there")):
            cues.append("late_night_low_energy")
            return ToneState(
                tone=UserTone.TIRED.value,
                confidence=0.72,
                cues=cues,
                is_late_night=True,
            )

        # 4. Check for Focused / Work Flow
        if current_mode in ("coding", "focus", "hardware"):
            cues.append(f"mode_{current_mode}")
            return ToneState(
                tone=UserTone.FOCUSED.value,
                confidence=0.80,
                cues=cues,
                is_late_night=is_late_night,
            )

        # 5. Default Neutral Baseline
        return ToneState(
            tone=UserTone.NEUTRAL.value,
            confidence=0.95,
            cues=["standard_interaction"],
            is_late_night=is_late_night,
        )
