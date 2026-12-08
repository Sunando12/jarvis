"""Playwright Skill Plugin for J.A.R.V.I.S.

Provides headless Chromium web search, dynamic DOM page reading,
source citation grounding, time-aware queries, cancellation token cleanup,
and Sandbox guardrail compliance.
"""
from __future__ import annotations

import logging
import re
import urllib.parse
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple, Type
from pydantic import BaseModel, Field

from config import SETTINGS
from gui_controller import ActionResult
from plugins.base import BasePlugin

logger = logging.getLogger("jarvis.plugins.playwright")


# ── Pydantic Argument Schemas ───────────────────────────────────────────────

class WebSearchArgs(BaseModel):
    query: str = Field(..., min_length=1, description="Search query string to look up on the live web")
    max_results: int = Field(default=5, ge=1, le=10, description="Maximum number of search result summaries to return")


class FetchPageArgs(BaseModel):
    url: str = Field(..., min_length=4, description="Full HTTP/HTTPS URL of the web page to load and read")
    max_chars: int = Field(default=3500, ge=500, le=10000, description="Maximum character length of extracted page content")


# ── Playwright Plugin Implementation ─────────────────────────────────────────

class PlaywrightPlugin(BasePlugin):
    """Playwright-powered headless web search and live page extraction for J.A.R.V.I.S."""

    name = "Playwright"
    description = "Live web search, dynamic web page reader, and real-time information retrieval using headless Chromium"
    version = "1.0.0"

    # Private and loopback IP/hostname patterns blocked when Sandbox mode is ON
    _RESTRICTED_HOSTS = re.compile(
        r"^(localhost|127\.\d+\.\d+\.\d+|0\.0\.0\.0|::1|10\.\d+\.\d+\.\d+|"
        r"192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+|169\.254\.\d+\.\d+)$",
        re.IGNORECASE,
    )

    def __init__(
        self,
        log_callback: Callable[[str], None] = lambda _: None,
        hud_notify: Optional[Callable[[str, str], None]] = None,
        speak_callback: Optional[Callable[[str], None]] = None,
        abort_checker: Optional[Callable[[], bool]] = None,
        sandbox_checker: Optional[Callable[[], bool]] = None,
    ) -> None:
        super().__init__(log_callback)
        self.hud_notify = hud_notify
        self.speak = speak_callback
        self.abort_checker = abort_checker
        self.sandbox_checker = sandbox_checker

    def is_aborted(self) -> bool:
        """Check if an emergency stop or cancellation was signaled."""
        if self.abort_checker and callable(self.abort_checker):
            try:
                return bool(self.abort_checker())
            except Exception:
                return False
        return False

    def is_sandbox_on(self) -> bool:
        """Check if J.A.R.V.I.S. sandbox mode is active."""
        if self.sandbox_checker and callable(self.sandbox_checker):
            try:
                return bool(self.sandbox_checker())
            except Exception:
                pass
        return getattr(SETTINGS, "sandbox_mode", True)

    def _check_sandbox_url(self, url: str) -> Tuple[bool, str]:
        """Validate URL against Sandbox security guardrails."""
        if not self.is_sandbox_on():
            return True, "Sandbox OFF: unrestricted."

        parsed = urllib.parse.urlparse(url)
        if parsed.scheme.lower() != "https":
            return False, f"Sandbox violation: Insecure or unsupported scheme '{parsed.scheme}'. Only HTTPS is permitted when Sandbox is ON."

        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return False, "Sandbox violation: Invalid or missing hostname."

        if self._RESTRICTED_HOSTS.match(hostname):
            return False, f"Sandbox violation: Access to local/private network host '{hostname}' is restricted when Sandbox is ON."

        return True, "URL allowed by Sandbox guardrails."

    def _inject_time_context(self, query: str) -> str:
        """Inject current calendar year/month into time-sensitive queries so results are up to date."""
        now = datetime.now()
        current_year = str(now.year)
        current_month = now.strftime("%B")
        q_lower = query.lower()

        time_keywords = ("latest", "recent", "current", "today", "live", "weather", "newest", "score", "scores", "version", "release")
        if any(kw in q_lower for kw in time_keywords):
            if current_year not in query:
                return f"{query} {current_month} {current_year}".strip()
        return query

    # ── Core Action: web_search ──────────────────────────────────────────────

    def web_search(self, query: str, max_results: int = 5) -> ActionResult:
        """Execute a headless Chromium web search using DuckDuckGo HTML/Lite."""
        if self.is_aborted():
            return ActionResult(False, "Search aborted: Stop signal received prior to search execution.", data={"aborted": True})

        search_query = self._inject_time_context(query.strip())
        self.log(f"Playwright web search initiated for: '{search_query}' (max_results={max_results})")

        # Verify Playwright availability
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
        except (ImportError, ModuleNotFoundError) as exc:
            msg = "Playwright is not installed. To enable live web search, run: pip install playwright && python -m playwright install chromium"
            logger.warning(msg)
            self.log(f"[Playwright] {msg}")
            return ActionResult(False, msg, data={"installed": False, "error": str(exc)})
        except Exception as exc:
            msg = f"Playwright initialization error: {exc}"
            logger.error(msg)
            self.log(f"[Playwright] {msg}")
            return ActionResult(False, msg, data={"installed": False, "error": str(exc)})

        encoded_query = urllib.parse.quote_plus(search_query)
        search_url = f"https://html.duckduckgo.com/html/?q={encoded_query}"

        allowed, reason = self._check_sandbox_url(search_url)
        if not allowed:
            return ActionResult(False, reason, data={"query": search_query, "sandbox_blocked": True})

        browser = None
        context = None
        page = None
        results: List[Dict[str, str]] = []

        try:
            with sync_playwright() as p:
                if self.is_aborted():
                    return ActionResult(False, "Search aborted by user.", data={"aborted": True})

                try:
                    browser = p.chromium.launch(headless=True)
                except Exception as launch_err:
                    msg = f"Chromium browser binaries are missing. Run 'python -m playwright install chromium' to install them. ({launch_err})"
                    logger.warning(msg)
                    self.log(f"[Playwright] {msg}")
                    return ActionResult(False, msg, data={"chromium_installed": False, "error": str(launch_err)})

                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                    viewport={"width": 1280, "height": 800},
                )
                page = context.new_page()

                # Block heavy assets to optimize latency and minimize RAM
                def _route_filter(route):
                    if route.request.resource_type in {"image", "media", "font"}:
                        try:
                            route.abort()
                        except Exception:
                            pass
                    else:
                        try:
                            route.continue_()
                        except Exception:
                            pass

                page.route("**/*", _route_filter)

                if self.is_aborted():
                    return ActionResult(False, "Search aborted by user.", data={"aborted": True})

                # Navigate to search endpoint
                page.goto(search_url, wait_until="domcontentloaded", timeout=12000)

                # Wait for search results container
                try:
                    page.wait_for_selector(".result", timeout=8000)
                except Exception:
                    pass  # Will inspect elements below or handle empty results

                if self.is_aborted():
                    return ActionResult(False, "Search aborted by user.", data={"aborted": True})

                result_elements = page.query_selector_all(".result")
                for el in result_elements:
                    if len(results) >= max_results:
                        break

                    title_el = el.query_selector(".result__title a")
                    snippet_el = el.query_selector(".result__snippet")
                    url_el = el.query_selector(".result__url")

                    if not title_el:
                        continue

                    title = (title_el.inner_text() or "").strip()
                    raw_href = (title_el.get_attribute("href") or "").strip()

                    # DuckDuckGo wraps outbound URLs in /l/?uddg=...
                    clean_url = raw_href
                    if "uddg=" in raw_href:
                        parsed_uddg = urllib.parse.parse_qs(urllib.parse.urlparse(raw_href).query)
                        if "uddg" in parsed_uddg and parsed_uddg["uddg"]:
                            clean_url = parsed_uddg["uddg"][0]

                    snippet = (snippet_el.inner_text() or "").strip() if snippet_el else ""

                    if title and clean_url and not clean_url.startswith("/"):
                        results.append({
                            "title": title,
                            "url": clean_url,
                            "snippet": snippet,
                        })

        except Exception as exc:
            err_msg = f"Web search encountered an error: {exc}"
            logger.exception(err_msg)
            self.log(f"[Playwright] {err_msg}")
            return ActionResult(False, err_msg, data={"query": search_query, "error": str(exc)})
        finally:
            if page:
                try:
                    page.close()
                except Exception:
                    pass
            if context:
                try:
                    context.close()
                except Exception:
                    pass
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass

        if not results:
            msg = f"No search results found for '{search_query}'. The service may have encountered a challenge or query limits."
            return ActionResult(True, msg, data={"query": search_query, "results": [], "count": 0})

        # Format grounded summary with explicit citations
        summary_lines = [f"Found {len(results)} live web search result(s) for '{search_query}':\n"]
        for idx, r in enumerate(results, 1):
            summary_lines.append(f"{idx}. {r['title']}\n   Source: {r['url']}\n   Snippet: {r['snippet']}\n")

        summary_text = "\n".join(summary_lines).strip()
        self.log(f"Playwright web search completed with {len(results)} source(s).")
        return ActionResult(
            True,
            summary_text,
            data={"query": search_query, "results": results, "count": len(results)},
        )

    # ── Core Action: fetch_page ──────────────────────────────────────────────

    def fetch_page(self, url: str, max_chars: int = 3500) -> ActionResult:
        """Fetch and extract clean text from any URL using headless Chromium."""
        if self.is_aborted():
            return ActionResult(False, "Page fetch aborted: Stop signal received prior to execution.", data={"aborted": True})

        url = url.strip()
        self.log(f"Playwright fetching page: {url}")

        allowed, reason = self._check_sandbox_url(url)
        if not allowed:
            self.log(f"[Playwright] {reason}")
            return ActionResult(False, reason, data={"url": url, "sandbox_blocked": True})

        # Verify Playwright availability
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
        except (ImportError, ModuleNotFoundError) as exc:
            msg = "Playwright is not installed. To enable page reading, run: pip install playwright && python -m playwright install chromium"
            logger.warning(msg)
            self.log(f"[Playwright] {msg}")
            return ActionResult(False, msg, data={"installed": False, "error": str(exc)})
        except Exception as exc:
            msg = f"Playwright initialization error: {exc}"
            logger.error(msg)
            self.log(f"[Playwright] {msg}")
            return ActionResult(False, msg, data={"installed": False, "error": str(exc)})

        browser = None
        context = None
        page = None
        extracted_text = ""
        page_title = ""

        try:
            with sync_playwright() as p:
                if self.is_aborted():
                    return ActionResult(False, "Page fetch aborted by user.", data={"aborted": True})

                try:
                    browser = p.chromium.launch(headless=True)
                except Exception as launch_err:
                    msg = f"Chromium browser binaries are missing. Run 'python -m playwright install chromium'. ({launch_err})"
                    logger.warning(msg)
                    return ActionResult(False, msg, data={"chromium_installed": False, "error": str(launch_err)})

                context = browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                    viewport={"width": 1280, "height": 800},
                )
                page = context.new_page()

                # Block heavy images, media, and fonts
                page.route(
                    "**/*",
                    lambda route: route.abort() if route.request.resource_type in {"image", "media", "font"} else route.continue_(),
                )

                if self.is_aborted():
                    return ActionResult(False, "Page fetch aborted by user.", data={"aborted": True})

                response = page.goto(url, wait_until="domcontentloaded", timeout=15000)

                status_code = response.status if response else 0
                if status_code in {403, 401}:
                    return ActionResult(
                        False,
                        f"Page access denied (HTTP {status_code}) at {url}. The site may require authentication or block automated inspection.",
                        data={"url": url, "status_code": status_code},
                    )

                page_title = page.title() or url

                # Extract cleaned readable text by removing navigational/ad noise
                extracted_text = page.evaluate("""() => {
                    const removeSelectors = ['script', 'style', 'noscript', 'nav', 'footer', 'header', 'svg', 'iframe', 'ad', '.ad', '#ad'];
                    for (const sel of removeSelectors) {
                        document.querySelectorAll(sel).forEach(el => el.remove());
                    }
                    const mainContent = document.querySelector('main, article, #content, .content, #main, body');
                    return mainContent ? mainContent.innerText : document.body.innerText;
                }""") or ""

        except Exception as exc:
            err_msg = f"Failed to fetch page from {url}: {exc}"
            logger.exception(err_msg)
            self.log(f"[Playwright] {err_msg}")
            return ActionResult(False, err_msg, data={"url": url, "error": str(exc)})
        finally:
            if page:
                try:
                    page.close()
                except Exception:
                    pass
            if context:
                try:
                    context.close()
                except Exception:
                    pass
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass

        # Clean whitespace and enforce Ollama context limits
        clean_text = " ".join((extracted_text or "").split())
        truncated = False
        if len(clean_text) > max_chars:
            clean_text = clean_text[:max_chars] + " ... [Truncated for local context size]"
            truncated = True

        formatted_report = (
            f"[Source: {page_title} | {url}]\n\n"
            f"{clean_text if clean_text else 'No readable text content found on page.'}"
        )

        self.log(f"Playwright fetched {len(clean_text)} characters from '{page_title}'.")
        return ActionResult(
            True,
            formatted_report,
            data={
                "url": url,
                "title": page_title,
                "character_count": len(clean_text),
                "truncated": truncated,
            },
        )

    # ── Tool & Intent Manifests ──────────────────────────────────────────────

    def get_tools(self) -> List[Tuple[str, Type[BaseModel], Callable[..., ActionResult], bool]]:
        """Return tools provided by the Playwright skill."""
        return [
            ("web_search", WebSearchArgs, self.web_search, False),
            ("fetch_page", FetchPageArgs, self.fetch_page, False),
        ]

    def get_intent_patterns(self) -> List[Tuple[str, str, float, str, Dict[str, Any]]]:
        """Return dynamic regex patterns for fast routing of real-time and web-lookup requests."""
        return [
            # Direct search queries: "search the web for...", "google...", "look up..."
            (
                r"\b(?:search|look\s*up|google|browse|find)\s+(?:the\s+web\s+for|online\s+for|web\s+for|for\s+)?(?P<query>.+)$",
                "web_search",
                0.97,
                "web_search",
                {},
            ),
            # Time-sensitive / real-time inquiries: "what is the latest...", "current news...", "today's..."
            (
                r"\b(?:what\s+(?:is|are)\s+(?:the\s+)?(?:latest|current|recent|newest)|(?:latest|current|recent|newest|today'?s?|live))\s+(?P<query>(?:news|score|scores|weather|price|stock|update|events?|info|information|\w+).*)$",
                "web_search",
                0.96,
                "web_search",
                {},
            ),
            # Direct weather lookup: "weather in Tokyo", "what's the weather for London"
            (
                r"\b(?:what\s+is\s+the\s+weather|current\s+weather|weather\s+in|weather\s+for)\s+(?P<query>.+)$",
                "web_search",
                0.97,
                "web_search",
                {},
            ),
            # Page scraping / fetching: "fetch https://...", "read page https://..."
            (
                r"\b(?:fetch|read(?:\s+page)?|scrape|summarize\s+page|open\s+page)\s+(?P<url>https?://\S+)$",
                "fetch_page",
                0.98,
                "fetch_page",
                {},
            ),
        ]
