"""Wake-word detection, phonetic tolerance, and conversational follow-up parser for J.A.R.V.I.S.

Provides:
- Case-insensitive, punctuation-tolerant wake-word parsing
- Support for compound wake greetings ("Hey Jarvis", "OK Jarvis", "Hello Jarvis")
- Phonetic near-miss tolerance ("jarvid", "jarviss", "javis")
- Trailing command extraction with clean punctuation stripping
- Follow-up conversational window state management
"""
from __future__ import annotations

import re
import time
from typing import Callable, Optional, Tuple


class WakeWordParser:
    """Parses raw spoken transcripts for wake-word triggers and command payloads."""

    def __init__(
        self,
        wake_word: str = "jarvis",
        follow_up_timeout_s: float = 8.0,
        log_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.wake_word = wake_word.strip().lower()
        self.follow_up_timeout_s = follow_up_timeout_s
        self.log = log_cb or (lambda _: None)

        self._follow_up_until = 0.0

        # Build resilient regex pattern matching wake prefixes and phonetic near-misses
        # e.g., (?:hey|ok|okay|hello|hi)?\s*(?:jarvis|jarvid|jarviss|javis)
        variants = [re.escape(self.wake_word), "jarvid", "jarviss", "javis"]
        variants_pattern = "|".join(variants)
        self._wake_regex = re.compile(
            rf"\b(?:hey|ok|okay|hello|hi|yo)?\s*(?:{variants_pattern})\b",
            re.IGNORECASE,
        )

    def is_in_follow_up(self) -> bool:
        """Return True if currently within the active follow-up conversational window."""
        return time.monotonic() < self._follow_up_until

    def start_follow_up(self, duration_s: Optional[float] = None) -> None:
        """Activate the follow-up window."""
        dur = duration_s if duration_s is not None else self.follow_up_timeout_s
        self._follow_up_until = time.monotonic() + dur

    def clear_follow_up(self) -> None:
        """Clear active follow-up window."""
        self._follow_up_until = 0.0

    def parse(self, raw_transcript: str) -> Tuple[bool, str, bool]:
        """Parse raw transcript.

        Returns:
            (is_matched, command_text, enter_follow_up)
            - is_matched: True if wake word detected or active follow-up window.
            - command_text: Extracted command (empty if wake word only).
            - enter_follow_up: True if follow-up window should be maintained/opened.
        """
        clean_text = raw_transcript.strip().strip('"').strip("'")
        if not clean_text:
            return False, "", False

        # 1. Check for explicit wake word in transcript
        match = self._wake_regex.search(clean_text)
        if match:
            # Wake word detected!
            wake_span = match.span()
            # Command is whatever follows the wake word (or precedes it if phrased strangely)
            command_after = clean_text[wake_span[1]:].strip()
            command_before = clean_text[:wake_span[0]].strip()

            command = command_after if command_after else command_before
            # Strip leading/trailing punctuation
            command = re.sub(r"^[\s,.:;!?—\-]+|[\s,.:;!?—\-]+$", "", command).strip()

            self.start_follow_up()
            return True, command, True

        # 2. Check if inside conversational follow-up window
        if self.is_in_follow_up():
            # In follow-up window, entire phrase is treated as continuation command
            command = re.sub(r"^[\s,.:;!?—\-]+|[\s,.:;!?—\-]+$", "", clean_text).strip()
            # Refresh follow-up window for continuous back-and-forth conversation
            self.start_follow_up()
            return True, command, True

        return False, "", False
