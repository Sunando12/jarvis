"""Text cleaner for text-to-speech synthesis in J.A.R.V.I.S.

Strips markdown syntax, raw code blocks, URLs, emojis, and robotic formatting
so that spoken responses sound natural, fluent, and conversational.
"""
from __future__ import annotations

import json
import re


class TextCleaner:
    """Prepares text for natural speech synthesis by removing visual/code artifacts."""

    # Markdown elements
    _CODE_BLOCK_RE = re.compile(r"```[\w\-]*\n(.*?)```", re.DOTALL)
    _INLINE_CODE_RE = re.compile(r"`([^`]+)`")
    _MARKDOWN_LINK_RE = re.compile(r"\[([^\]]+)\]\([^\)]+\)")
    _URL_RE = re.compile(r"https?://\S+|www\.\S+")
    _HEADER_RE = re.compile(r"^\s*#{1,6}\s+", re.MULTILINE)
    _BULLET_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
    _NUMBERED_LIST_RE = re.compile(r"^\s*\d+\.\s+", re.MULTILINE)
    _BOLD_ITALIC_RE = re.compile(r"(\*{1,3}|_{1,3}|~{2})(.*?)\1")
    _BLOCKQUOTE_RE = re.compile(r"^\s*>\s*", re.MULTILINE)
    _TABLE_PIPE_RE = re.compile(r"\|")
    _EMOJI_RE = re.compile(
        r"[\U00010000-\U0010ffff]|[\u2600-\u27bf]|[\u2300-\u23ff]|[\u2b50-\u2b55]",
        re.UNICODE,
    )
    _SPECIAL_CHARS_RE = re.compile(r"[#*_~`^<>{}\[\]\\]")
    _EXTRA_SPACES_RE = re.compile(r"\s+")

    @classmethod
    def clean_for_speech(cls, text: str) -> str:
        """Transform formatted LLM output into clean, spoken English."""
        if not text:
            return ""

        # 1. If text is a raw JSON payload, extract text field or unwrap
        stripped = text.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                data = json.loads(stripped)
                if isinstance(data, dict):
                    for key in ("response", "message", "text", "content", "reply"):
                        if key in data and isinstance(data[key], str):
                            text = data[key]
                            break
                    if "name" in data and data.get("name") == "type_in_focused_app":
                        args = data.get("arguments", {})
                        if isinstance(args, dict) and "text" in args:
                            text = str(args["text"])
            except Exception:
                pass

        # 2. Replace multi-line code blocks with a brief spoken placeholder
        def _replace_code_block(match: re.Match[str]) -> str:
            code = match.group(1).strip()
            # If short snippet, e.g. 1 line
            lines = [line.strip() for line in code.splitlines() if line.strip()]
            if len(lines) <= 2:
                return f" {', '.join(lines)} "
            return " Here is the code. "

        text = cls._CODE_BLOCK_RE.sub(_replace_code_block, text)

        # 3. Handle inline code: keep contents without backticks
        text = cls._INLINE_CODE_RE.sub(r"\1", text)

        # 4. Markdown links: keep link anchor text, drop URL
        text = cls._MARKDOWN_LINK_RE.sub(r"\1", text)

        # 5. Raw URLs: replace with "the website" or domain name
        def _clean_url(match: re.Match[str]) -> str:
            url = match.group(0)
            if "youtube.com" in url or "youtu.be" in url:
                return "YouTube"
            if "github.com" in url:
                return "GitHub"
            if "google.com" in url:
                return "Google"
            return "the website"

        text = cls._URL_RE.sub(_clean_url, text)

        # 6. Headers and lists
        text = cls._HEADER_RE.sub("", text)
        text = cls._BULLET_RE.sub("", text)
        text = cls._NUMBERED_LIST_RE.sub("", text)
        text = cls._BLOCKQUOTE_RE.sub("", text)
        text = cls._TABLE_PIPE_RE.sub(" ", text)

        # 7. Filter stage directions e.g. *sighs*, [softly], (chuckles) BEFORE bold/italic stripping
        stage_cues = (
            "sigh", "chuckle", "smile", "laugh", "pause", "softly", "gently",
            "warmly", "calmly", "empath", "nods", "grins", "winks"
        )
        def _strip_stage_dir(m: re.Match[str]) -> str:
            val = m.group(0).lower()
            if any(cue in val for cue in stage_cues):
                return ""
            return m.group(0)

        text = re.sub(r"(\*[^*]+\*|\[[^\]]+\]|\([a-zA-Z\s]{3,30}\))", _strip_stage_dir, text)

        # 8. Formatting markers (bold, italic, strikethrough)
        # Apply twice for nested tags e.g. ***bold italic***
        text = cls._BOLD_ITALIC_RE.sub(r"\2", text)
        text = cls._BOLD_ITALIC_RE.sub(r"\2", text)

        # 9. Emojis and stray markdown symbols
        text = cls._EMOJI_RE.sub("", text)
        text = cls._SPECIAL_CHARS_RE.sub("", text)

        # 10. Clean extra whitespace
        text = cls._EXTRA_SPACES_RE.sub(" ", text).strip()

        return text

    @classmethod
    def split_sentences(cls, text: str) -> list[str]:
        """Split text into sentences for sentence-by-sentence streaming TTS."""
        if not text:
            return []
        # Split on ., ?, ! followed by space or newline, while keeping punctuation
        raw_parts = re.split(r"([.?!]+(?:\s+|\n+|$))", text)
        sentences: list[str] = []
        current = ""
        for part in raw_parts:
            current += part
            if re.search(r"[.?!]+(?:\s+|\n+|$)", part):
                cleaned = cls.clean_for_speech(current).strip()
                if cleaned:
                    sentences.append(cleaned)
                current = ""
        if current.strip():
            cleaned = cls.clean_for_speech(current).strip()
            if cleaned:
                sentences.append(cleaned)
        return sentences
