# J.A.R.V.I.S. 2.0 — Complete Codebase Audit & Engineering Roadmap

**Target Repository:** `<PROJECT_ROOT>`  
**Audit Date:** 2026-12-19  
**Baseline Commit:** `bc9070d Initial commit: J.A.R.V.I.S. local assistant`  

---

## 1. Executive Summary & Baseline Verification

J.A.R.V.I.S. is a ~14,000-line Python Windows desktop assistant combining a Tkinter HUD (`hud_modern.py`, `hud_ui.py`), local Ollama inference (`llm_brain.py`, `router/model_router.py`), voice I/O (`audio_io.py`, `voice/`), Windows GUI automation (`gui_controller.py`), SQLite memory (`memory_store.py`), plugins (`plugins/`), and initial extensions for hardware (`hardware_lab/`), vision (`vision/`), MCP (`mcp_client/`), and git inspection (`sentinel/`).

While the project has strong foundational ideas (cooperative `threading.Event` cancellation, Pydantic tool validation, SQLite WAL mode, stage latency profiling, and a non-blocking hardware monitor), it currently suffers from **critical runtime bugs, architectural coupling, security bypasses, unguarded concurrency, and disconnected subsystems** that prevent it from operating as a reliable systems engineering platform.

### Observed Test & Benchmark Baseline
* **`pytest` execution:** `285 passed, 7 errors in 55.45s`
  * **7 Setup Errors (`tests/test_hud.py::TestHUDStateTransitions`):** `_tkinter.TclError: couldn't read file ".../tcl/tk8.6/ttk/spinbox.tcl": no such file or directory`. The local Python 3.11 Tcl/Tk installation is incomplete, and `hud_modern.py` / `tests/conftest.py` point `TK_LIBRARY` to `sys.prefix\tcl\tk8.6`.
  * **Native Windows Fatal Exception (`0x80010108`):** Observed during `tests/test_playwright_skill.py::test_doctor_run_all_includes_playwright` inside `core/doctor.py:check_audio_pipeline` -> `voice/whisper_stt.py:_ensure_model()` (`faster_whisper.WhisperModel` initialization) while COM/keyboard threads were active.
* **`python benchmarks.py` execution:** Completed in `0.37s`, reporting `PASS` on all 5 micro-benchmarks, **but** left an untracked `temp_bench_mem.db` file in the repo root (unclosed SQLite handle on Windows) and benchmarked invalid/nonexistent tool names (`open_app`, `type_text`), measuring fast-path rejection rather than actual Pydantic validation.

---

## 2. Detailed Codebase Audit (12 Dimensions)

### 2.1 Architectural Weaknesses
1. **God-Object Orchestrator (`main.py` — 808 lines):** `Jarvis` directly owns UI lifecycle, audio I/O, hotkeys, mode state, sandbox state, memory persistence, LLM loop, tool dispatch, grounding, and telemetry in a single class (`_run()` alone is ~390 lines).
2. **Split-Brain Tool Definitions:** Tool schemas are duplicated across three unsynchronized locations:
   * `llm_brain.py` (`TOOL_SCHEMAS`: 18 tools)
   * `tools/registry.py` (`ToolRegistry._schema_map`: 31 tools)
   * `gui_controller.py` (methods on `GUIController`)
   Tools added to `ToolRegistry` (e.g., `analyze_screen`, `list_serial_ports`, `lookup_pinout`, `get_repo_status`, plugin tools) are **invisible to the LLM planner** because `llm_brain.py` sends the hardcoded `TOOL_SCHEMAS` list.
3. **Disconnected Subsystems:**
   * `mcp_client/bridge.py` (`MCPClientBridge`) is never initialized in `main.py` or wired into `ToolRegistry`.
   * `hardware_lab/embedded_tools.py:flash_firmware()` is never registered in `tools/registry.py` or exposed in `gui_controller.py`.
   * `core/planner.py` creates a `TaskPlan` in `main.py` (lines 408–412), logs it, and **discards it**—the LLM loop never tracks or executes `PlanStep`s.
4. **Global Singletons Everywhere:** `get_tool_registry()`, `get_model_router()`, `get_hardware_monitor()`, `get_model_health_tracker()`, `get_plugin_manager()`, `get_mcp_bridge()`, `get_hardware_lab()`, `get_screen_analyzer()`, `get_repo_sentinel()`, `get_speaker_verifier()`, and `MACRO_ENGINE` make isolated testing and lifecycle teardown brittle.

### 2.2 Circular Dependencies & Critical Runtime Bugs
1. **Silent Plugin Loader Crash (`main.py:119`):** `main.py` uses `Path(__file__).resolve().parent / "plugins"` without importing `pathlib.Path` (and uses `Optional[Any]` on line 39 without importing `Optional`). Line 119 raises `NameError: name 'Path' is not defined`, which is swallowed by `except Exception`, silently disabling all dynamic plugins at runtime.
2. **Boot Probe `AttributeError` (`core/boot_sequence.py:234`):** `_probe_tools_plugins` calls `registry.list_tools()`, but `ToolRegistry` in `tools/registry.py` has no `list_tools()` method, causing the boot stage to fail into `DEGRADED`.
3. **Broken Macro Action (`core/macro_engine.py:53`):** The built-in `syscheck` macro invokes `"get_system_telemetry"`, which does not exist in `GUIController` or `ToolRegistry` (the actual tool is `"system_info"`).
4. **Missing `Tuple` Import (`sentinel/repo_sentinel.py:24`):** `_run_git` uses `Tuple[bool, str]` in its signature without importing `Tuple` from `typing` (masked only by `from __future__ import annotations`).
5. **Duplicate Pattern in `intent_router.py` (lines 139 vs 173):** `spotify_search` regex is matched twice in `route()`.

### 2.3 Memory Leaks & Unbounded Growth
1. **Unclosed SQLite Handle in Benchmarks (`benchmarks.py:108-128`):** `LocalMemory(test_db)` is never closed before `os.remove(test_db)`, failing with `PermissionError` on Windows and leaking `temp_bench_mem.db`.
2. **Unbounded SQLite Tables (`memory_store.py`):** `events` and `chat_history` grow indefinitely with no retention policy, TTL/expiration, or compaction.
3. **Unpruned Timer Lists:** `core/macro_engine.py` (`self._active_timers`) and `plugins/productivity_plugin.py` (`self._active_timers`) append `threading.Timer` / `threading.Thread` objects and never remove completed ones.
4. **Duplicate Logging Handlers (`logging_setup.py:71-76`):** Calling `setup_logging(..., hud_callback=...)` multiple times appends a new `HUDLogHandler` on every call without deduplication.
5. **Unbounded `telemetry.jsonl` (`core/telemetry.py`):** `StageProfiler` appends to `logs/telemetry.jsonl` indefinitely with no rotation or size cap.

### 2.4 Threading Problems
1. **Unlocked SQLite Reads (`memory_store.py:70, 136`):** `get_all_user_facts()` and `retrieve_semantic_context()` access `self._connection` without acquiring `self._lock`, risking `sqlite3.ProgrammingError` or race conditions under concurrent threads.
2. **Non-Atomic Abort Flag (`gui_controller.py:59`):** `self._abort` is a plain `bool` mutated across threads rather than a `threading.Event`.
3. **Unguarded Caches & State:** `gui_controller.py._start_menu_cache` and `voice/tts_engine.py._muted` are read/written across threads without locks.
4. **Request Dropping (`main.py:374`):** `self._processing.acquire(blocking=False)` drops any concurrent request with `"Already processing a request"` instead of queuing/prioritizing tasks.
5. **Watchdog Recovery Race (`watchdog.py:63-71`):** `trigger_recovery()` calls `on_hang_detected()` (`abort()`) and `notify_finish()`, but cannot forcibly reclaim `self._processing` if the worker thread is blocked in a synchronous C call or `urlopen`.

### 2.5 Blocking Operations
1. **MCP STDIO Deadlock & Hang (`mcp_client/bridge.py:45-93`):**
   * `stderr=subprocess.PIPE` is never drained; any MCP server emitting >4–64 KB to stderr will deadlock.
   * `self.process.stdout.readline()` has **no timeout** and runs while holding `self._lock`, hanging the caller indefinitely if a server stalls.
2. **Synchronous HTTP Without Socket Abort (`llm_brain.py:156`):** `chat()` uses blocking `urlopen(..., timeout=180.0)` and cannot close the socket mid-flight on `abort_event` (unlike `stream_chat_sentences()`).
3. **Synchronous `time.sleep` in Automation (`gui_controller.py:286, 736, 755, 848`):** Blocks caller threads and ignores `abort_event` during sleep intervals.
4. **Synchronous PowerShell in Constructor (`core/hardware_monitor.py:174`):** `HardwareMonitor.__init__` spawns `powershell -NoProfile -Command Get-CimInstance ...` synchronously (up to 3s) during startup.

### 2.6 Unsafe Subprocess Handling
1. **`shell=True` Command Execution:**
   * `gui_controller.py:228`: `subprocess.Popen(f'start "" "{target}"', shell=True)` — unsanitized `{target}` passed to shell.
   * `gui_controller.py:427`: `subprocess.Popen([str(path)], shell=True)` for non-`.py` scripts.
   * `hardware_lab/embedded_tools.py:93`: `subprocess.check_output("chcp 437 >nul & mode", shell=True, ...)`.
2. **Unrestricted `cmd.exe /k` (`gui_controller.py:146`):** `open_command_prompt(command=...)` passes arbitrary strings to `cmd.exe /k`.
3. **Untrusted MCP Server Spawning (`mcp_client/bridge.py:45`):** Spawns arbitrary commands from `data/mcp_servers.json` with inherited environment/privileges and no sandboxing or resource limits.

### 2.7 Incomplete Implementations
1. **Agent Runtime:** No task queue, durable checkpoints, retry/backoff policies, prioritization, or specialized agent roles.
2. **Memory Architecture (`memory_store.py`):** Keyword-overlap + rank-decay only; no vector embeddings, FTS5, episodic/procedural separation, consolidation, provenance, expiration, or user inspection/deletion API.
3. **Model Orchestration (`llm_brain.py`, `router/model_router.py`):** Hardcoded to Ollama HTTP `/api/chat` with regex keyword routing; no provider adapters, capability registry, context-window budgeting, token accounting, or structured output validation.
4. **Research Engine:** `PlaywrightPlugin` provides basic DuckDuckGo HTML scraping + page text dump; no multi-source synthesis, claim verification, conflict comparison, provenance tracking, or research history.
5. **Hardware Lab (`hardware_lab/embedded_tools.py`):** Static dictionary of 5 boards + `esptool.py` wrapper; no serial monitor, firmware/ELF/bin analysis, Arduino/STM32/Pico toolchains, or workspace.
6. **Vision (`vision/screen_analyzer.py`):** Single-shot `ImageGrab` + Ollama `llava:latest` `/api/generate`; no OCR, UIA + visual fusion, change detection, or privacy/redaction controls.
7. **Telemetry (`core/telemetry.py`):** Local JSONL stage timings only; no correlation IDs, distributed traces, error classification, or memory/GPU profiling per task.

### 2.8 Incorrect Abstractions
1. **`GUIController` Monolith (`gui_controller.py` — 853 lines):** Mixes low-level Win32/PyAutoGUI input, process launching, clipboard, Spotify, knowledge search, macro execution, vision, hardware lab, and git status.
2. **`setattr` Monkey-Patching (`gui_controller.py:839`):** `register_custom_action` mutates `GUIController` attributes dynamically via `setattr(self, name, handler)`.
3. **`gui_controller.ActionResult` as Universal Return Type:** Non-GUI modules (`hardware_lab`, `mcp_client`, `vision`, `sentinel`, `plugins`) all import `ActionResult` from `gui_controller.py`, coupling headless subsystems to `pyautogui`/`pygetwindow`/`comtypes`.

### 2.9 Performance Bottlenecks
1. **Linear Memory Scan (`memory_store.py:136-159`):** Runs Python `re.findall` and `json.loads` on every candidate row on every query instead of SQLite FTS5 / indexed queries.
2. **Uncached Filesystem Walk (`core/knowledge_search.py:50`):** Walks the directory tree and reads files from disk on every query.
3. **Sequential Model Health Polling (`core/model_health.py:212-254`):** Issues blocking HTTP `POST /api/show` sequentially for every model every 6 seconds.
4. **Heuristic Speaker Verification (`voice/speaker_verification.py:19-56`):** Uses 32-bin log-FFT energy rather than speaker embeddings (MFCC/x-vector), which is sensitive to microphone/room changes.

### 2.10 Security Weaknesses
1. **Voice-Activated Sandbox Disable (`intent_router.py:61`, `main.py:437`):** Saying *"disable sandbox"* or *"unlock sandbox"* immediately turns off all safety guardrails without confirmation or authentication.
2. **Missing High-Impact Classification (`tools/registry.py:46-51`):** `open_command_prompt`, `type_in_focused_app`, `click_ui_element`, `press_shortcut`, and `set_clipboard_text` are not in `HIGH_IMPACT_TOOLS`.
3. **SSRF Gap (`plugins/playwright_plugin.py:83-99`):** `_check_sandbox_url` checks only the literal hostname string, not resolved DNS IPs (vulnerable to DNS rebinding / `nip.io` / HTTP redirects to `127.0.0.1` or `169.254.169.254`).
4. **Fail-Open Biometric Gate (`voice/speaker_verification.py:140-159`):** `verify()` returns `True` when no profile is enrolled or when an exception occurs.
5. **No Dedicated Security Audit Log or Path/Network Policy Engine.**

### 2.11 Missing Dependencies
`requirements.txt` lists only 8 packages (`pyautogui`, `PyGetWindow`, `pywinauto`, `keyboard`, `pyttsx3`, `SpeechRecognition`, `PyAudio`, `playwright`), omitting core runtime and test dependencies actually imported by the codebase:
`pydantic`, `psutil`, `nvidia-ml-py` (or `pynvml`), `numpy`, `scipy`, `sounddevice`, `faster-whisper`, `pyserial`, `Pillow`, `pywin32`, `pytest`.

### 2.12 Testing Gaps
1. **Environment-Broken UI Tests:** All 7 tests in `tests/test_hud.py` error on Tcl/Tk initialization (`spinbox.tcl` missing).
2. **Heavy Mocking:** `test_actions.py`, `test_sandbox.py`, `test_mcp_client.py`, `test_vision.py`, `test_hardware_lab.py` mock subprocesses/HTTP/GUI calls, leaving real integration untested.
3. **Missing Test Suites:** No retrieval precision/recall evaluations, no agent checkpoint/retry/cancellation stress tests, no security/SSRF/injection tests, no provider-adapter contract tests, and no reproducible benchmark regression gates.

---

## 3. Staged Implementation Roadmap (Stages 2–14)

| Phase | Stages Covered | Key Deliverables & Engineering Goals |
| :--- | :--- | :--- |
| **Phase 0: Stabilization & Safety Baseline** | Pre-Stage 2 | Fix `main.py` missing `Path`/`Optional` imports; fix `ToolRegistry.list_tools()` & `macro_engine` `system_info`; lock `memory_store.py` reads; eliminate `shell=True`; fix `benchmarks.py` DB close & tool names; update `requirements.txt`; guard `test_hud.py` / `doctor.py` against broken Tcl/Tk & Whisper crash. |
| **Phase 1: Core Runtime, Security & Observability** | Stages 2, 6, 10, 11 | Build `core/runtime/` (explicit lifecycle states, durable SQLite-backed task checkpoints, priority queue, cancellation propagation, retry/timeout policies, structured concurrency); centralize `ActionResult` in `core/contracts.py`; unify `ToolRegistry` -> LLM tool schema export; implement `core/security/` (least-privilege policy engine, sandboxed subprocess runner, audit log, consent gates, no voice sandbox disable); upgrade `core/telemetry.py` with correlation IDs, spans, and error classification. |
| **Phase 2: Memory & Model Orchestration** | Stages 3, 4 | Upgrade `memory_store.py` to hybrid retrieval (SQLite FTS5 + local vector embeddings/TF-IDF cosine + recency), episodic/procedural/preference layers, provenance, TTL/expiration, consolidation, and inspect/edit/delete APIs + precision/recall evals. Build provider-independent `llm/` adapter layer (Ollama + OpenAI-compatible/local adapters), capability registry, context-window budgeting, token accounting, latency tracking, and structured output validation. |
| **Phase 3: Specialized Agents & Research Engine** | Stages 2, 5 | Implement specialized agents (Research, Coding, Systems, Hardware, Computer Interaction, Planning, Verification) on the new runtime with deterministic workflows where appropriate. Build `research/` engine (multi-source search, evidence extraction, conflict comparison, provenance, claim verification, structured reports). |
| **Phase 4: Hardware Lab, Vision & Hardened MCP** | Stages 7, 8, 9 | Expand `hardware_lab/` (ESP32, Arduino, STM32, Pico pinouts/toolchains, serial monitor, firmware/ELF analysis, project workspace, confirmation-gated flashing). Upgrade `vision/screen_analyzer.py` (OCR, UIA+visual fusion, change detection, privacy controls). Harden `mcp_client/bridge.py` (non-blocking I/O, stderr drain thread, request timeouts, JSON-RPC validation, untrusted server boundaries, plugin versioning). |
| **Phase 5: Verification, Benchmarks & Documentation** | Stages 12, 13, 14 | Separate unit/mocked tests from real integration, security, stress, and eval suites; build reproducible benchmark suite (`benchmarks.py`); author `ARCHITECTURE.md`, `TECHNICAL_DESIGN.md`, `SECURITY.md`, `PERFORMANCE.md`, `TESTING.md`, `ROADMAP.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, and update `README.md`. |
