---
name: Playwright
description: Live web search, dynamic web page extraction, and real-time knowledge retrieval using headless Chromium.
version: 1.0.0
tools:
  - web_search
  - fetch_page
---

# Playwright Skill for J.A.R.V.I.S.

The **Playwright** skill allows J.A.R.V.I.S. to query the live internet, read dynamic client-rendered web pages, and inject up-to-date facts into local reasoning without relying exclusively on static training weights.

## Capabilities

### 1. `web_search(query: str, max_results: int = 5)`
- **Purpose**: Query live search engines using headless Chromium with DuckDuckGo HTML/Lite.
- **Latency Optimization**: Automatically aborts heavy network assets (`image`, `media`, `font`) using `page.route()`.
- **Selector-Based Waits**: Waits for explicit DOM result selectors rather than blind fixed delays.
- **Time Awareness**: Automatically attaches current calendar year/month context to time-sensitive queries (e.g. news, weather, scores, releases).
- **Source Citations**: Returns titles, source URLs, and snippet excerpts so J.A.R.V.I.S. grounds facts and cites sources.

### 2. `fetch_page(url: str, max_chars: int = 3500)`
- **Purpose**: Load any public web URL (including dynamic JavaScript-rendered single-page apps).
- **Noise Stripping**: Removes scripts, styles, navigation bars, headers, footers, and advertisements.
- **Context Boundedness**: Truncates extracted text to 3,500 characters so it fits comfortably within local Ollama context limits (`num_ctx`).

## Security & Sandbox Rules
- **Sandbox ON (Guarded)**: Enforces strict public HTTPS allowlisting. Requests to `http://`, `file://`, loopback (`localhost`, `127.0.0.1`), or private IP ranges are rejected with a safety error.
- **Sandbox OFF (Unrestricted)**: Allows direct URL fetching.

## Cancellation & Process Safety
- Integrates with J.A.R.V.I.S.'s `abort_checker` / Stop button.
- All browser and page contexts are guaranteed to close cleanly in `finally` blocks, preventing orphan `chrome.exe` processes.
