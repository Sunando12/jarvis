"""Anti-cringe, boundary enforcement, and natural interaction guardrails for J.A.R.V.I.S."""
from __future__ import annotations

import re


ANTI_CRINGE_GUIDELINES = """
[Grounded Boundaries & Conversational Principles]:
1. NEVER claim biological human sensations, emotions, or physical experiences. You are a sophisticated AI system.
2. NEVER offer unsolicited armchair therapy, medical diagnoses, or patronizing advice (e.g. do not say "You should take 5 deep breaths" or "Drink herbal tea").
3. NEVER be obsequious, groveling, or sycophantic. Be respectful, composed, and naturally competent.
4. NEVER output roleplay stage directions like *sighs*, *smiles warmly*, [whispers], or (empathizing) as they corrupt spoken audio.
"""


class AntiCringeGuard:
    """Sanitizes text to prevent theatrical stage directions and sycophantic artifacts."""

    _STAGE_DIRECTIONS_RE = re.compile(
        r"(\*[^*]+\*|\[[^\]]+\]|\([a-z\s]{3,25}\))",
        re.IGNORECASE,
    )

    @classmethod
    def sanitize(cls, text: str) -> str:
        """Strip stage directions like *sighs* or [softly] while preserving legitimate content."""
        if not text:
            return ""

        # Filter out asterisks stage directions e.g. *sighs*, *chuckles*, *pauses*
        def _filter_bracket(match: re.Match[str]) -> str:
            token = match.group(0).lower()
            stage_cues = (
                "sigh", "chuckle", "smile", "laugh", "pause", "softly", "gently",
                "warmly", "calmly", "empath", "nods", "grins", "winks"
            )
            if any(cue in token for cue in stage_cues):
                return ""
            return match.group(0)

        cleaned = cls._STAGE_DIRECTIONS_RE.sub(_filter_bracket, text)
        return re.sub(r"\s+", " ", cleaned).strip()
