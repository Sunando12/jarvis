from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from config import SETTINGS
from intent_router import IntentRouter
from llm_brain import OllamaBrain
from memory_store import LocalMemory


class IntentRouterTests(unittest.TestCase):
    def test_known_site_uses_direct_url_tool(self) -> None:
        intent = IntentRouter().route("Jarvis, open YouTube in Chrome")
        self.assertEqual(intent.tool, "open_website")
        self.assertEqual(intent.arguments, {"url_or_alias": "youtube", "browser": "chrome"})

    def test_search_is_deterministic(self) -> None:
        intent = IntentRouter().route("search for Windows accessibility tips")
        self.assertEqual(intent.tool, "search_web_in_browser")
        self.assertEqual(intent.arguments["query"], "windows accessibility tips")

    def test_app_and_window_commands_bypass_llm(self) -> None:
        app = IntentRouter().route("Jarvis, open Spotify please")
        focus = IntentRouter().route("focus Spotify")
        self.assertEqual(app.tool, "open_application")
        self.assertEqual(app.arguments, {"name": "spotify"})
        self.assertEqual(focus.tool, "focus_window")
        self.assertEqual(focus.arguments, {"title_contains": "spotify"})

    def test_conversational_greetings_bypass_llm(self) -> None:
        hello = IntentRouter().route("Hello Jarvis")
        status = IntentRouter().route("how are you")
        identity = IntentRouter().route("who are you")
        thanks = IntentRouter().route("thank you")
        self.assertEqual(hello.name, "greeting")
        self.assertEqual(status.name, "status_query")
        self.assertEqual(identity.name, "identity_query")
        self.assertEqual(thanks.name, "gratitude")

    def test_mode_intents(self) -> None:
        coding = IntentRouter().route("switch to coding mode")
        focus = IntentRouter().route("enable focus mode")
        current = IntentRouter().route("what mode are you in")
        self.assertEqual(coding.name, "switch_mode")
        self.assertEqual(coding.arguments, {"mode": "coding"})
        self.assertEqual(focus.name, "switch_mode")
        self.assertEqual(focus.arguments, {"mode": "focus"})
        self.assertEqual(current.name, "query_mode")


class MemoryTests(unittest.TestCase):
    def test_preferences_and_events_are_local(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            memory = LocalMemory(Path(directory) / "memory.sqlite3")
            memory.set_preference("browser", "chrome")
            memory.record("command", "open youtube")
            self.assertEqual(memory.get_preference("browser"), "chrome")
            self.assertEqual(memory.context()[0].text, "open youtube")
            memory.close()


class ModelConfigurationTests(unittest.TestCase):
    def test_loopback_endpoints_include_primary_and_fallback(self) -> None:
        endpoints = list(OllamaBrain()._endpoints())
        self.assertEqual(endpoints[0], SETTINGS.ollama_url)
        self.assertIn(SETTINGS.ollama_fallback_url, endpoints)

    def test_smaller_qwen_is_accepted_when_preferred_tag_differs(self) -> None:
        brain = OllamaBrain()
        brain._get_json = lambda path: {"models": [{"name": "qwen2.5-coder:latest"}]}  # type: ignore[method-assign]
        self.assertEqual(brain.detect_model(), "qwen2.5-coder:latest")

    def test_safe_textual_tool_call_is_recovered(self) -> None:
        reply = OllamaBrain._parse_text_tool_calls('{"name":"open_application","arguments":{"name":"calendar"}}')
        self.assertEqual(reply[0]["function"]["name"], "open_application")

    def test_textual_typing_call_is_not_recovered(self) -> None:
        reply = OllamaBrain._parse_text_tool_calls('{"name":"type_in_focused_app","arguments":{"text":"hello"}}')
        self.assertEqual(reply, [])

    def test_clean_spoken_response_unwraps_json_message(self) -> None:
        raw = '{"name": "type_in_focused_app", "arguments": {"text": "I am doing well, thank you!"}}'
        cleaned = OllamaBrain.clean_spoken_response(raw)
        self.assertEqual(cleaned, "I am doing well, thank you!")

    def test_clean_spoken_response_leaves_plain_text(self) -> None:
        plain = "Task completed successfully."
        self.assertEqual(OllamaBrain.clean_spoken_response(plain), plain)


if __name__ == "__main__":
    unittest.main()
