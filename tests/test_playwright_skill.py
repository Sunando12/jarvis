"""Unit and integration tests for the Playwright Skill Plugin.

Runs 100% offline using mocked Playwright objects, local HTML fixtures,
and synthetic routes to verify intent routing, asset blocking, context truncation,
source grounding, Sandbox guardrails, and Stop token cancellation.
"""
from __future__ import annotations

import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

from gui_controller import ActionResult, GUIController
from intent_router import IntentRouter
from plugins.playwright_plugin import (
    FetchPageArgs,
    PlaywrightPlugin,
    WebSearchArgs,
)
from tools.registry import ToolRegistry


class TestPlaywrightPluginMetadataAndSchemas(unittest.TestCase):
    def setUp(self) -> None:
        self.plugin = PlaywrightPlugin()

    def test_plugin_metadata(self) -> None:
        self.assertEqual(self.plugin.name, "Playwright")
        self.assertEqual(self.plugin.version, "1.0.0")
        self.assertIn("headless Chromium", self.plugin.description)

    def test_tools_manifest(self) -> None:
        tools = self.plugin.get_tools()
        self.assertEqual(len(tools), 2)
        tool_names = [t[0] for t in tools]
        self.assertIn("web_search", tool_names)
        self.assertIn("fetch_page", tool_names)

        # Check Pydantic schemas
        search_tool = next(t for t in tools if t[0] == "web_search")
        self.assertEqual(search_tool[1], WebSearchArgs)
        self.assertFalse(search_tool[3])  # Not high-impact

        fetch_tool = next(t for t in tools if t[0] == "fetch_page")
        self.assertEqual(fetch_tool[1], FetchPageArgs)
        self.assertFalse(fetch_tool[3])


class TestPlaywrightIntentRouting(unittest.TestCase):
    def setUp(self) -> None:
        self.router = IntentRouter()
        self.plugin = PlaywrightPlugin()
        for pat, intent, conf, tool, args in self.plugin.get_intent_patterns():
            self.router.register_custom_pattern(pat, intent, conf, tool, args)

    def test_direct_search_routing(self) -> None:
        queries = [
            "search the web for quantum computing advancements",
            "search for artificial intelligence news",
            "look up latest python documentation",
            "google rust vs python performance benchmarks",
        ]
        for q in queries:
            routed = self.router.route(q)
            self.assertEqual(routed.name, "web_search", f"Failed to route: {q}")
            self.assertEqual(routed.tool, "web_search")
            self.assertTrue(routed.arguments and "query" in routed.arguments)

    def test_realtime_time_sensitive_routing(self) -> None:
        queries = [
            "what is the latest typescript version",
            "current news in tech industry",
            "today's stock market summary",
            "live score premier league",
        ]
        for q in queries:
            routed = self.router.route(q)
            self.assertEqual(routed.name, "web_search", f"Failed to route: {q}")
            self.assertEqual(routed.tool, "web_search")

    def test_weather_routing(self) -> None:
        queries = [
            "what is the weather in Paris",
            "current weather for Tokyo",
            "weather in New York",
        ]
        for q in queries:
            routed = self.router.route(q)
            self.assertEqual(routed.name, "web_search", f"Failed to route: {q}")
            self.assertEqual(routed.tool, "web_search")

    def test_fetch_page_routing(self) -> None:
        queries = [
            "fetch https://en.wikipedia.org/wiki/Alan_Turing",
            "read page https://news.ycombinator.com",
            "scrape https://docs.python.org/3/whatsnew/3.12.html",
        ]
        for q in queries:
            routed = self.router.route(q)
            self.assertEqual(routed.name, "fetch_page", f"Failed to route: {q}")
            self.assertEqual(routed.tool, "fetch_page")
            self.assertTrue(routed.arguments and "url" in routed.arguments)

    def test_time_context_injection(self) -> None:
        current_year = str(datetime.now().year)
        injected = self.plugin._inject_time_context("latest nvidia gpu release")
        self.assertIn(current_year, injected)

        # Query that already has the year should not duplicate
        already_has_year = f"latest python news {current_year}"
        self.assertEqual(self.plugin._inject_time_context(already_has_year), already_has_year)


class TestPlaywrightSandboxGuardrails(unittest.TestCase):
    def test_sandbox_on_blocks_insecure_or_private_urls(self) -> None:
        plugin = PlaywrightPlugin(sandbox_checker=lambda: True)

        # Insecure HTTP
        allowed, reason = plugin._check_sandbox_url("http://example.com")
        self.assertFalse(allowed)
        self.assertIn("Only HTTPS is permitted", reason)

        # Loopback / Localhost
        allowed, reason = plugin._check_sandbox_url("https://localhost:8080/admin")
        self.assertFalse(allowed)
        self.assertIn("local/private network", reason)

        allowed, reason = plugin._check_sandbox_url("https://127.0.0.1:5000")
        self.assertFalse(allowed)
        self.assertIn("local/private network", reason)

        # Private IP ranges
        allowed, reason = plugin._check_sandbox_url("https://192.168.1.1/router")
        self.assertFalse(allowed)
        self.assertIn("local/private network", reason)

        allowed, reason = plugin._check_sandbox_url("https://10.0.0.5/api")
        self.assertFalse(allowed)
        self.assertIn("local/private network", reason)

        # Valid public HTTPS URL
        allowed, reason = plugin._check_sandbox_url("https://en.wikipedia.org/wiki/Main_Page")
        self.assertTrue(allowed)
        self.assertIn("allowed", reason.lower())

    def test_sandbox_off_permits_unrestricted_urls(self) -> None:
        plugin = PlaywrightPlugin(sandbox_checker=lambda: False)

        # Localhost permitted when sandbox is OFF
        allowed, reason = plugin._check_sandbox_url("http://localhost:8080")
        self.assertTrue(allowed)
        self.assertIn("unrestricted", reason.lower())

        allowed, reason = plugin._check_sandbox_url("http://192.168.1.1")
        self.assertTrue(allowed)


class TestPlaywrightMockedSearchAndPageReading(unittest.TestCase):
    def setUp(self) -> None:
        self.logs: list[str] = []
        self.plugin = PlaywrightPlugin(log_callback=self.logs.append, sandbox_checker=lambda: False)

    def test_web_search_with_mocked_playwright(self) -> None:
        # Mock DOM element for a search result
        mock_el = MagicMock()
        mock_title = MagicMock()
        mock_title.inner_text.return_value = "Python 3.12 Release Highlights"
        mock_title.get_attribute.return_value = "https://html.duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2Fwhatsnew%2F3.12.html"

        mock_snippet = MagicMock()
        mock_snippet.inner_text.return_value = "This article explains the new features in Python 3.12 compared to 3.11."

        mock_el.query_selector.side_effect = lambda sel: (
            mock_title if "result__title" in sel
            else mock_snippet if "result__snippet" in sel
            else None
        )

        mock_page = MagicMock()
        mock_page.query_selector_all.return_value = [mock_el]

        mock_context = MagicMock()
        mock_context.new_page.return_value = mock_page

        mock_browser = MagicMock()
        mock_browser.new_context.return_value = mock_context

        mock_pw_instance = MagicMock()
        mock_pw_instance.chromium.launch.return_value = mock_browser

        mock_sync_pw = MagicMock()
        mock_sync_pw.return_value.__enter__.return_value = mock_pw_instance

        with patch.dict("sys.modules", {"playwright": MagicMock(), "playwright.sync_api": MagicMock(sync_playwright=mock_sync_pw)}):
            res = self.plugin.web_search("latest python 3.12 features", max_results=3)

            self.assertTrue(res.ok)
            self.assertEqual(res.data.get("count"), 1)
            self.assertIn("Python 3.12 Release Highlights", res.message)
            self.assertIn("https://docs.python.org/3/whatsnew/3.12.html", res.message)
            self.assertIn("Source:", res.message)

            # Verify heavy assets filter was registered
            mock_page.route.assert_called_once()
            filter_fn = mock_page.route.call_args[0][1]

            # Test route filter logic
            img_route = MagicMock()
            img_route.request.resource_type = "image"
            filter_fn(img_route)
            img_route.abort.assert_called_once()

            doc_route = MagicMock()
            doc_route.request.resource_type = "document"
            filter_fn(doc_route)
            doc_route.continue_.assert_called_once()

            # Verify resource cleanup occurred
            mock_page.close.assert_called_once()
            mock_context.close.assert_called_once()
            mock_browser.close.assert_called_once()

    def test_fetch_page_content_extraction_and_truncation(self) -> None:
        mock_response = MagicMock()
        mock_response.status = 200

        mock_page = MagicMock()
        mock_page.goto.return_value = mock_response
        mock_page.title.return_value = "Sample Tech Documentation"
        # Simulate large page content > 3500 characters
        mock_page.evaluate.return_value = "Important architecture details. " * 200

        mock_context = MagicMock()
        mock_context.new_page.return_value = mock_page
        mock_browser = MagicMock()
        mock_browser.new_context.return_value = mock_context
        mock_pw_instance = MagicMock()
        mock_pw_instance.chromium.launch.return_value = mock_browser
        mock_sync_pw = MagicMock()
        mock_sync_pw.return_value.__enter__.return_value = mock_pw_instance

        with patch.dict("sys.modules", {"playwright": MagicMock(), "playwright.sync_api": MagicMock(sync_playwright=mock_sync_pw)}):
            res = self.plugin.fetch_page("https://example.com/docs", max_chars=1000)

            self.assertTrue(res.ok)
            self.assertTrue(res.data.get("truncated"))
            self.assertIn("[Truncated for local context size]", res.message)
            self.assertIn("[Source: Sample Tech Documentation | https://example.com/docs]", res.message)

            # Verify cleanup
            mock_page.close.assert_called_once()
            mock_context.close.assert_called_once()
            mock_browser.close.assert_called_once()

    def test_fetch_page_denied_status_code(self) -> None:
        mock_response = MagicMock()
        mock_response.status = 403

        mock_page = MagicMock()
        mock_page.goto.return_value = mock_response

        mock_context = MagicMock()
        mock_context.new_page.return_value = mock_page
        mock_browser = MagicMock()
        mock_browser.new_context.return_value = mock_context
        mock_pw_instance = MagicMock()
        mock_pw_instance.chromium.launch.return_value = mock_browser
        mock_sync_pw = MagicMock()
        mock_sync_pw.return_value.__enter__.return_value = mock_pw_instance

        with patch.dict("sys.modules", {"playwright": MagicMock(), "playwright.sync_api": MagicMock(sync_playwright=mock_sync_pw)}):
            res = self.plugin.fetch_page("https://example.com/private")
            self.assertFalse(res.ok)
            self.assertIn("HTTP 403", res.message)


class TestPlaywrightCancellationAndFallbacks(unittest.TestCase):
    def test_stop_signal_aborts_search_immediately(self) -> None:
        # Abort checker signaling True (Stop button clicked)
        plugin = PlaywrightPlugin(abort_checker=lambda: True)

        res = plugin.web_search("some search query")
        self.assertFalse(res.ok)
        self.assertTrue(res.data.get("aborted"))
        self.assertIn("aborted", res.message.lower())

    def test_stop_signal_aborts_fetch_immediately(self) -> None:
        plugin = PlaywrightPlugin(abort_checker=lambda: True)

        res = plugin.fetch_page("https://example.com")
        self.assertFalse(res.ok)
        self.assertTrue(res.data.get("aborted"))
        self.assertIn("aborted", res.message.lower())

    def test_graceful_handling_when_playwright_missing(self) -> None:
        plugin = PlaywrightPlugin(abort_checker=lambda: False, sandbox_checker=lambda: False)

        with patch.dict("sys.modules", {"playwright": None, "playwright.sync_api": None}):
            res = plugin.web_search("quantum computing")
            self.assertFalse(res.ok)
            self.assertFalse(res.data.get("installed"))
            self.assertIn("pip install playwright", res.message)

            res_fetch = plugin.fetch_page("https://example.com")
            self.assertFalse(res_fetch.ok)
            self.assertFalse(res_fetch.data.get("installed"))
            self.assertIn("pip install playwright", res_fetch.message)


class TestDoctorPlaywrightDiagnostic(unittest.TestCase):
    def test_doctor_contains_playwright_check(self) -> None:
        from core.doctor import DoctorDiagnostic
        doc = DoctorDiagnostic()
        results = doc.check_playwright()

        self.assertEqual(len(results), 2)
        names = [r.name for r in results]
        self.assertIn("playwright_package", names)
        self.assertIn("chromium_binary", names)
        self.assertFalse(results[0].is_critical)
        self.assertEqual(results[0].category, "Web Search & Browser Automation")

    def test_doctor_run_all_includes_playwright(self) -> None:
        from core.doctor import DoctorDiagnostic
        doc = DoctorDiagnostic()
        success, all_results = doc.run_all()

        categories = {r.category for r in all_results}
        self.assertIn("Web Search & Browser Automation", categories)
        self.assertTrue(success, "Doctor check should succeed even if optional playwright is not installed")


if __name__ == "__main__":
    unittest.main()
