"""Emotional intelligence and conversational empathy package for J.A.R.V.I.S."""
from emotion.anti_cringe import AntiCringeGuard
from emotion.persona_adapter import PersonaAdapter
from emotion.tone_detector import ToneDetector, ToneState, UserTone

__all__ = ["ToneDetector", "ToneState", "UserTone", "PersonaAdapter", "AntiCringeGuard"]
