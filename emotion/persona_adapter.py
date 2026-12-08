"""Adaptive persona and pacing calibration based on detected conversational tone."""
from __future__ import annotations

from typing import Optional

from emotion.anti_cringe import ANTI_CRINGE_GUIDELINES
from emotion.tone_detector import ToneState, UserTone


class PersonaAdapter:
    """Maps conversational tone context to tailored system prompt calibration."""

    _TONE_PROMPTS = {
        UserTone.STRESSED_OR_STUCK.value: (
            "The user is experiencing technical friction or stress. Adopt a steady, calming, "
            "solution-oriented demeanor. Acknowledge the hurdle briefly with quiet confidence, "
            "avoid melodrama or excessive cheerfulness, and focus on one clear, actionable next step to get unstuck."
        ),
        UserTone.TIRED.value: (
            "The user is fatigued or working late. Be gentle, warm, and exceptionally concise. "
            "Keep explanations brief, minimize cognitive load, and avoid dumping long walls of text or unsolicited tasks."
        ),
        UserTone.UPBEAT_OR_PLAYFUL.value: (
            "The user is upbeat, celebratory, or playful. Match their energy with light, witty "
            "J.A.R.V.I.S. warmth and banter, celebrating wins naturally without being over-the-top or sycophantic."
        ),
        UserTone.FOCUSED.value: (
            "The user is in deep focus. Deliver direct, precise answers with zero conversational distraction or fluff."
        ),
        UserTone.NEUTRAL.value: (
            "Maintain a composed, articulate, and helpful British assistant persona."
        ),
    }

    def get_tone_guidance(self, tone_state: ToneState) -> str:
        """Return targeted tone calibration instructions."""
        base = self._TONE_PROMPTS.get(tone_state.tone, self._TONE_PROMPTS[UserTone.NEUTRAL.value])
        if tone_state.is_late_night and tone_state.tone != UserTone.TIRED.value:
            base += " Note: It is late at night, so keep audio responses brief."
        return base

    def combine_guidance(
        self,
        mode_addon: Optional[str] = None,
        tone_state: Optional[ToneState] = None,
    ) -> str:
        """Combine operational mode guidance with adaptive tone calibration and anti-cringe boundaries."""
        parts = []
        if mode_addon:
            parts.append(f"[Mode Guidance]: {mode_addon}")
        if tone_state:
            parts.append(f"[Tone Calibration]: {self.get_tone_guidance(tone_state)}")
        parts.append(ANTI_CRINGE_GUIDELINES.strip())
        return "\n\n".join(parts)
