"""Unit tests for casual voice, text cleaner, two-layer memory, and chat gating."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from intent_router import IntentRouter
from memory_store import LocalMemory
from modes import ModeManager, ModeType
from voice.text_cleaner import TextCleaner
from voice.tts_engine import TTSEngine


class TestTextCleaner(unittest.TestCase):
    """Verify markdown, URL, code block, and formatting cleanup for natural speech."""

    def test_strip_markdown_bold_and_italics(self) -> None:
        raw = "This is **extremely** important and *quite* subtle."
        cleaned = TextCleaner.clean_for_speech(raw)
        self.assertEqual(cleaned, "This is extremely important and quite subtle.")

    def test_strip_headers_and_bullets(self) -> None:
        raw = "# Introduction\nHere are the facts:\n- First item\n- Second item\n* Third item"
        cleaned = TextCleaner.clean_for_speech(raw)
        self.assertNotIn("#", cleaned)
        self.assertNotIn("-", cleaned)
        self.assertIn("First item", cleaned)
        self.assertIn("Second item", cleaned)

    def test_strip_markdown_links(self) -> None:
        raw = "Check out [Wikipedia](https://en.wikipedia.org) for details."
        cleaned = TextCleaner.clean_for_speech(raw)
        self.assertIn("Wikipedia", cleaned)
        self.assertNotIn("https://", cleaned)

    def test_url_cleaning(self) -> None:
        raw = "Opening https://www.youtube.com/watch?v=abc right now."
        cleaned = TextCleaner.clean_for_speech(raw)
        self.assertIn("YouTube", cleaned)
        self.assertNotIn("https://", cleaned)

    def test_code_block_replacement(self) -> None:
        raw = "Sure, here is the script:\n```python\nfor i in range(10):\n    print(i)\n    x = i * 2\n```\nLet me know if that works."
        cleaned = TextCleaner.clean_for_speech(raw)
        self.assertIn("Here is the code", cleaned)
        self.assertNotIn("```", cleaned)

    def test_sentence_splitting(self) -> None:
        text = "Hello sir! It is a pleasant morning. Would you like a system summary? Very good."
        sentences = TextCleaner.split_sentences(text)
        self.assertEqual(len(sentences), 4)
        self.assertIn("Hello sir", sentences[0])
        self.assertIn("pleasant morning", sentences[1])
        self.assertIn("system summary", sentences[2])
        self.assertIn("Very good", sentences[3])


class TestTwoLayerMemory(unittest.TestCase):
    """Verify durable user facts (Layer 1) and rolling dialogue turns (Layer 2)."""

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_memory.sqlite3"
        self.memory = LocalMemory(self.db_path)

    def tearDown(self) -> None:
        self.memory.close()
        self.tmp_dir.cleanup()

    def test_layer1_durable_facts(self) -> None:
        self.memory.set_user_fact("user_name", "Sunando")
        self.memory.set_user_fact("preferred_browser", "Chrome")

        self.assertEqual(self.memory.get_user_fact("user_name"), "Sunando")
        facts = self.memory.get_all_user_facts()
        self.assertEqual(facts["user_name"], "Sunando")
        self.assertEqual(facts["preferred_browser"], "Chrome")

    def test_layer2_rolling_turns(self) -> None:
        self.memory.add_chat_turn("user", "Hello Jarvis")
        self.memory.add_chat_turn("assistant", "Good day sir.")
        self.memory.add_chat_turn("user", "What is quantum computing?")
        self.memory.add_chat_turn("assistant", "It is computing based on quantum mechanics.")

        turns = self.memory.get_recent_chat_turns(limit=10)
        self.assertEqual(len(turns), 4)
        self.assertEqual(turns[0]["role"], "user")
        self.assertEqual(turns[0]["content"], "Hello Jarvis")
        self.assertEqual(turns[3]["role"], "assistant")

    def test_persona_context_generation(self) -> None:
        self.memory.set_user_fact("role", "Chief Engineer")
        self.memory.add_chat_turn("user", "Status report")
        self.memory.add_chat_turn("assistant", "All systems green.")

        ctx = self.memory.build_persona_context(chat_turn_limit=4)
        self.assertIn("Chief Engineer", ctx)
        self.assertIn("Status report", ctx)
        self.assertIn("All systems green", ctx)


class TestCasualChatGate(unittest.TestCase):
    """Verify intent routing between casual chat and automation actions."""

    def setUp(self) -> None:
        self.router = IntentRouter()

    def test_casual_questions_route_to_chat(self) -> None:
        questions = [
            "what is the theory of relativity?",
            "why is the sky blue?",
            "can you explain how black holes work?",
            "tell me a funny story about space travel",
            "I am feeling tired today",
            "what do you think of artificial intelligence?",
        ]
        for q in questions:
            intent = self.router.route(q)
            self.assertEqual(intent.name, "chat_conversation", f"Failed for: {q}")

    def test_action_commands_do_not_route_to_chat(self) -> None:
        actions = [
            "open notepad",
            "open chrome",
            "raise volume by 10",
            "snap window left",
            "close window",
        ]
        for a in actions:
            intent = self.router.route(a)
            self.assertNotEqual(intent.name, "chat_conversation", f"Mistakenly routed as chat: {a}")

    def test_coding_queries_route_to_planner(self) -> None:
        coding = [
            "write a python script to parse an ast",
            "debug this python function",
            "refactor this class algorithm",
        ]
        for c in coding:
            intent = self.router.route(c)
            self.assertEqual(intent.name, "llm_planner", f"Failed for: {c}")


class TestChatMode(unittest.TestCase):
    """Verify chat mode configuration and tool restrictions."""

    def setUp(self) -> None:
        self.modes = ModeManager()

    def test_switch_to_chat_mode(self) -> None:
        self.assertTrue(self.modes.set_mode("chat"))
        self.assertEqual(self.modes.current_mode, "chat")
        # In chat mode, desktop tools are completely restricted
        self.assertFalse(self.modes.is_tool_allowed("open_application"))
        self.assertFalse(self.modes.is_tool_allowed("adjust_system_volume"))


class TestBargeInInterruption(unittest.TestCase):
    """Verify that TTS engine interrupt clears speech queue."""

    def test_interrupt_clears_queue(self) -> None:
        tts = TTSEngine(rate=185)
        # Enqueue multiple sentences
        tts.speak("Sentence one.")
        tts.speak("Sentence two.")
        tts.speak("Sentence three.")

        # Interrupt immediately
        tts.interrupt()
        self.assertFalse(tts.is_speaking())
        self.assertTrue(tts._speech_queue.empty())
        tts.shutdown()


if __name__ == "__main__":
    unittest.main()
