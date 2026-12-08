# J.A.R.V.I.S. — Production Local Windows Assistant

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![Ollama](https://img.shields.io/badge/ollama-local%20llm-black.svg)](https://ollama.com/)
[![Tests Passing](https://img.shields.io/badge/tests-282%20passed-brightgreen.svg)]()
[![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6.svg)]()
[![Hardware: RTX%205050%20%7C%20i7--13620H%20%7C%2024GB%20DDR5-cyan.svg)]()
[![Skills: Playwright%20%7C%20Vision%20%7C%20MCP%20%7C%20Hardware%20Lab-cyan.svg)]()

A production-grade, local Windows desktop assistant and autonomous agent architecture. J.A.R.V.I.S. combines a futuristic **Dark Cyan HUD UI** with grounded **two-tier local LLM reasoning (Fast & Heavy tiers via Ollama)**, structured **Plan-Before-Act multi-step goal decomposition**, **grounding and uncertainty calibration**, **episodic semantic memory retrieval**, **dynamic Sandbox execution toggle**, **real-time hardware telemetry (RTX 5050 / i7-13620H / 24GB DDR5)**, and **zero-process-hang cooperative cancellation**.

---

## 1. System Architecture

```
                  +-------------------------------------------------------------+
                  |               User Input: Voice / Text / Hotkeys            |
                  |     (Wake-Word Listener | HUD Input | Esc Stop | Barge-In)  |
                  +------------------------------+------------------------------+
                                                 |
                                                 v
                  +-------------------------------------------------------------+
                  |              J.A.R.V.I.S. Orchestrator (main.py)            |
                  |     - Cooperative Abort Token (threading.Event)             |
                  |     - Background Watchdog Supervisor (watchdog.py)          |
                  |     - Latency Profiler & Telemetry (core/telemetry.py)       |
                  +------------------------------+------------------------------+
                                                 |
                 +-------------------------------+-------------------------------+
                 |                                                               |
                 v                                                               v
+---------------------------------+                             +---------------------------------+
|      Affect & Mode Engine       |                             |     Fast Heuristic Router       |
|  - ToneDetector (cues & energy) |                             |  - IntentRouter (intent_router) |
|  - PersonaAdapter (tone pacing) |                             |  - ModelRouter (2-tier Qwen)    |
|  - ModeManager (work/code/chat) |                             |  - TaskPlanner (plan-before-act)|
+----------------+----------------+                             +----------------+----------------+
                 |                                                               |
                 +-------------------------------+-------------------------------+
                                                 |
                                                 v
                  +-------------------------------------------------------------+
                  |                Two-Tier Local LLM Brain (Ollama)            |
                  |    - Fast Tier:  qwen2.5-coder:7b  (Instant banter & chat)  |
                  |    - Heavy Tier: qwen3.8-27b-64k   (Multi-step planning)    |
                  |    - Socket-level cooperative abort on Esc / Barge-In       |
                  +------------------------------+------------------------------+
                                                 |
                 +-------------------------------+-------------------------------+
                 |                                                               |
                 v                                                               v
+---------------------------------+                             +---------------------------------+
|     Validated Tool Registry     |                             |   Grounding & Self-Correction   |
|  - Pydantic v2 argument schemas |                             |  - GroundingVerifier            |
|  - High-impact confirmation UI  |                             |  - UI surface verification      |
|  - Pure Windows ctypes / keys   |                             |  - Uncertainty calibration      |
+----------------+----------------+                             +----------------+----------------+
                 |                                                               |
                 +-------------------------------+-------------------------------+
                                                 |
                                                 v
                  +-------------------------------------------------------------+
                  |                Episodic Memory & Storage Store              |
                  |    - SQLite3 WAL persistence (preferences & turns)          |
                  |    - Token overlap + Recency Decay Semantic Ranking         |
                  |    - JSONL Stage Latency Profiling (logs/telemetry.jsonl)   |
                  +-------------------------------------------------------------+
```

### Mermaid Flowchart

```mermaid
flowchart TD
    UI[Dark Cyan HUD & Push-to-Talk] -->|User Input| ORCH[JARVIS Core Orchestrator]
    ORCH --> AFFECT[Affect & Tone Calibration]
    ORCH --> ROUTE[Intent & Model Router]
    ROUTE -->|Complex Multi-Step| PLAN[TaskPlanner: Plan-Before-Act]
    ROUTE -->|Direct Tool Call| VAL[Pydantic Tool Registry]
    ROUTE -->|Conversational| BRAIN[Two-Tier Ollama Brain]
    
    PLAN --> BRAIN
    BRAIN -->|Streaming Sentences| AUDIO[Audio IO & Fast SAPI TTS]
    BRAIN -->|Tool Calls| VAL
    
    VAL -->|Execute Native Action| OS[Windows GUI / Virtual Keys / ShellExecuteW]
    OS -->|Inspect Surface| INSP[UI Surface Inspector]
    INSP --> VERIFY[GroundingVerifier & Uncertainty Calibrator]
    VERIFY -->|Verified Outcome| MEM[Local SQLite Memory & Episodic Retrieval]
    VERIFY -->|Spoken Response| AUDIO
    
    STOP[Esc Key / Stop Button / Barge-In] -.->|Cooperative Abort Event| ORCH
    WATCH[Watchdog Supervisor] -.->|Auto-Recovery on Hang| ORCH
```

---

## 2. Key Engineering Pillars & Production Quality

### A. Plan-Before-Act Multi-Step Reasoning (`core/planner.py`)
- **Decomposition**: Complex user prompts (e.g., *"first open Chrome, then search for neural networks, and also set volume to 50"*) are decomposed into ordered `PlanStep` units with unique identifiers and dependencies before execution.
- **Precondition Verification**: Inspects required binaries, system paths, and tool schemas prior to launching side-effect operations.
- **Real-Time Progress Tracking**: Emits structured step state (`[PENDING]`, `[IN_PROGRESS]`, `[COMPLETED]`, `[FAILED]`) to the Dark Cyan HUD timeline.

### B. Grounding & Uncertainty Calibration (`core/grounding.py`)
- **Hallucination Prevention**: Cross-references spoken responses against actual tool execution results and active window titles inspected via Windows UI Automation.
- **Failure Correction**: If an automation tool fails (e.g., missing binary), but the model attempts to claim success, the verifier intercepts the response and injects calibrated grounding (*"I attempted to execute open_app, but it failed..."*).
- **Uncertainty Bounds**: Explicitly prefaces assumptions (*"Assuming X, ..."*) when parameters or context are ambiguous rather than guessing silently.

### C. Episodic & Semantic Memory Retrieval (`memory_store.py`)
- **Two-Layer Persistence**: SQLite WAL storage for conversational turns, user preferences, and execution telemetry.
- **Hybrid Retrieval**: Combines token-level semantic overlap with an exponential recency decay penalty:
  $$\text{Score} = (\text{Token Overlap}) \times e^{-\lambda \cdot \Delta t}$$
- **Context Injection**: Automatically surfaces relevant historical successes and outcomes into the user's prompt without prompt bloating.

### D. Cooperative Cancellation & Barge-In Safety (`main.py`, `llm_brain.py`, `audio_io.py`)
- **Thread-Safe Abort**: Wired via `self._abort_event = threading.Event()` triggered by the interactive HUD `⏹ STOP` button, the `Esc` hotkey, or voice barge-in.
- **Socket-Level LLM Interruption**: Actively closes underlying HTTP/streaming response sockets to free local GPU/Ollama VRAM immediately.
- **Audio Queue Purge**: Drops pending synthesized speech blocks instantly so the assistant stops speaking within milliseconds of interruption.

### E. Stage Profiling & Observability (`core/telemetry.py`)
- **Microsecond Profiling**: Tracks per-stage execution durations across `routing`, `planning`, `tool_exec`, `grounding`, and `tts`.
- **Structured JSONL**: Telemetry events written to `logs/telemetry.jsonl` for offline regression analysis and latency monitoring.
- **HUD Live Telemetry**: Outputs formatted performance summaries directly to the HUD log (`[PERF] routing=6ms | tool_exec=12ms | total=18ms`).

### F. Diagnostic Health Suite (`core/doctor.py`)
- **6-Point Verification**: Verifies core Python packages, optional desktop automation modules, filesystem permissions, Ollama connectivity, local model inventories, and Windows interactive console sessions.
- **CLI Runner**: Executable via `python main.py --doctor` with actionable remediation guidance.

---

## 3. Key Architectural Decisions & Engineering Trade-Offs

| Decision | Chosen Architecture | Alternative Considered | Engineering Rationale |
| :--- | :--- | :--- | :--- |
| **Cancellation** | Cooperative `threading.Event` + Socket Close | `PyThreadState_SetAsyncExc` / Process Kill | Forcibly terminating threads holding Windows COM or SQLite file locks leads to memory corruption and orphaned GUI handles. Cooperative cancellation guarantees clean resource releases. |
| **Memory Search** | SQLite Token Overlap + Recency Decay | Heavy Vector DB (Chroma / FAISS) | Avoids 500MB+ C++ wheel dependencies, GPU memory contention with Ollama, and cold-start index load times while providing sub-millisecond retrieval on local desktop history. |
| **Native Controls** | Pure `ctypes` & Windows API Virtual Keys | External binary tools / `psutil` | Zero native compilation dependencies; guaranteed compatibility with Windows 10/11 system DLLs (`kernel32`, `user32`); lightning-fast execution (< 1ms). |
| **Model Tiers** | Two-Tier Routing (`7b` Fast / `27b` Heavy) | Single Large Model Monolith | Fast tier provides instant casual conversation and low-latency GUI actions; heavy tier is invoked strictly for complex multi-step reasoning plans. |
| **Safety Guard** | Visual Consent Modal for High-Impact Tools | Unrestricted Tool Execution | Critical operations (script running, closing applications, deletions) require explicit user approval via modal HUD dialog. |

---

## 4. Benchmark Verification

Automated micro-benchmarks measured via `python benchmarks.py`:

```
=================================================================
  J.A.R.V.I.S. Production Engineering Performance Benchmarks
=================================================================

[1/5] Benchmarking Intent Router Throughput...
  Queries per batch: 9
  Latency per query: 0.0065 ms
  Throughput:        153,319 queries/sec
  Target (< 2.0 ms): [PASS]

[2/5] Benchmarking Pydantic Tool Validation...
  Tools validated:   5 per batch
  Latency per call:  0.0013 ms
  Throughput:        764,924 validations/sec
  Target (< 0.5 ms): [PASS]

[3/5] Benchmarking Episodic Semantic Memory Retrieval...
  Database records:  200 records
  Retrieval latency: 0.324 ms
  Throughput:        3,083 queries/sec
  Target (< 15.0 ms): [PASS]

[4/5] Benchmarking Plan-Before-Act Task Decomposition...
  Complexity prompt: 'first open chrome then search for neural netw...'
  Planning latency:  0.007 ms
  Throughput:        142,012 plans/sec
  Target (< 5.0 ms): [PASS]

[5/5] Benchmarking Grounding & Uncertainty Calibration...
  Verification pair: action + factual verification
  Latency per check: 0.004 ms
  Throughput:        270,446 checks/sec
  Target (< 2.0 ms): [PASS]

=================================================================
  All benchmarks completed in 0.27 seconds.
=================================================================
```

---

## 5. Quickstart & Verification Guide

### 1. Environment Setup
Clone the repository and configure your environment:
```powershell
# Copy environment configuration template
cp .env.example .env

# Install required dependencies
pip install -r requirements.txt
```

### 2. Run System Diagnostics
Verify that your local Windows environment and dependencies are healthy:
```powershell
python main.py --doctor
```

### 3. Run Automated Tests & Benchmarks
Execute the full automated test suite (170 tests across 13 test suites via pytest or unittest):
```powershell
# Run full suite via pytest
pytest

# Or via standard library unittest
python -m unittest discover -s tests -p "test_*.py"

# Run micro-benchmarks
python benchmarks.py
```

### 4. Launch J.A.R.V.I.S.
- **Via VBScript (Silent / No Console Window)**: Double-click `outputs/Launch_JARVIS.vbs`.
- **Via Python CLI**:
  ```powershell
  python main.py
  ```

---

## 6. Project Layout

```
.
├── core/
│   ├── doctor.py           # 7-point production system health diagnostic
│   ├── hardware_monitor.py # Real-time CPU, RAM, and RTX 5050 telemetry engine
│   ├── model_health.py     # Non-blocking per-model health, VRAM, and latency engine
│   ├── knowledge_search.py # Local workspace documentation & notes search engine
│   ├── macro_engine.py     # Multi-step productivity macros and routines
│   ├── grounding.py        # Output verification & uncertainty calibrator
│   ├── planner.py          # Plan-Before-Act multi-step goal decomposition
│   └── telemetry.py        # Microsecond stage latency profiler & JSONL telemetry
├── emotion/
│   ├── persona_adapter.py  # Conversational empathy & pacing adapter
│   └── tone_detector.py    # Multi-signal affect & energy detector
├── plugins/
│   ├── base.py             # BasePlugin abstract interface
│   ├── loader.py           # Dynamic plugin discoverer & manager
│   └── productivity_plugin.py # Quick notes & background timers
├── router/
│   └── model_router.py     # Fast vs. Heavy Ollama model tier dispatcher
├── voice/
│   ├── audio_capture.py    # Resampling, pre-roll buffer, VAD endpointing & RMS metering
│   ├── wake_parser.py      # Resilient wake-word parser & follow-up window engine
│   ├── whisper_stt.py      # In-memory faster-whisper STT with domain vocab priming
│   ├── tts_engine.py       # Serialized neural Kokoro / SAPI TTS engine
│   └── text_cleaner.py     # Punctuation and formatting normalizer
├── tools/
│   ├── registry.py         # Pydantic v2 schemas & dynamic plugin registration
│   └── schemas.py          # Strict Pydantic argument validation schemas
├── tests/
│   ├── test_model_health.py# Per-model health, latency, and HUD telemetry tests
│   ├── test_spotify_hardcoded.py # Spotify song play & desktop control tests
│   ├── test_audio_pipeline.py # Audio capture, VAD, pre-roll, and wake-word tests
│   ├── test_briefing.py    # Startup salute and session briefing tests
│   ├── test_knowledge_search.py # Local knowledge base search tests
│   ├── test_macro_engine.py# Macro engine & routine sequence tests
│   ├── test_extra_features.py # Active context, Spotify, DND, and plugin tests
│   ├── test_actions.py     # Media, system_info, and script execution tests
│   ├── test_cancellation.py# Stop button, Esc key, and barge-in tests
│   ├── test_hardware.py    # Hardware telemetry, NVML, and sensor tests
│   ├── test_plugins.py     # Dynamic plugin discovery & execution tests
│   ├── test_productivity_tools.py # Clipboard & time-aware salute tests
│   └── ...                 # 236 total passing unit tests
├── outputs/
│   ├── Launch_JARVIS.vbs   # Silent Windows launcher (pythonw.exe)
│   └── Start_JARVIS.pyw    # Windowed launcher
├── Start_JARVIS.pyw        # Direct windowed launcher
├── run_jarvis.pyw          # Standard background windowed launcher
├── .env.example            # Environment configuration template
├── benchmarks.py           # Production performance benchmarking suite
├── config.py               # Central configuration with env variable support
├── gui_controller.py       # Native Windows ctypes, ShellExecuteW, and clipboard APIs
├── hud_modern.py           # Dark Cyan HUD UI with telemetry & mission panels
├── intent_router.py        # Sub-millisecond keyword/regex intent classifier
├── llm_brain.py            # Local Ollama streaming client with socket abort
├── main.py                 # Core orchestrator loop & event supervisor
└── watchdog.py             # Non-intrusive hang detection & auto-recovery
```

---

## 7. Operational Hotkeys & HUD Controls

- **`Esc` or `⏹ STOP`**: Immediately stops active LLM generation, tool execution, and audio speech.
- **`Ctrl+Alt+J`**: Push-to-talk trigger for voice input.
- **`Ctrl+Alt+M`**: Toggles audio speech mute / unmute.
- **`Ctrl+Alt+B`**: Delivers instant morning/session status briefing.
- **`Ctrl+Alt+F`**: Toggles Focus / Do-Not-Disturb mode.
- **`🛡️ SANDBOX: ON / OFF`**: Toggles safety guardrails vs. unrestricted desktop action execution.
- **`🔒 VOICE LOCK: ON / OFF`**: Toggles biometric speaker verification gating on incoming microphone commands.
- **`▼ LOG`**: Expands real-time diagnostic and latency telemetry logs.
- **`?`**: Displays keyboard shortcuts and runtime diagnostics.

---

## 8. Advanced Extensions & Specialized Skills

### A. Playwright Live Web Search & Scraping (`plugins/playwright_plugin.py`)
- Headless Chromium web search via DuckDuckGo HTML/Lite with selector-based waits (`page.wait_for_selector`).
- Asset blocking for `image`, `media`, and `font` resources via `page.route()` to conserve RAM and reduce latency.
- Time context injection and source citation headers (`[Source: Title | URL]`).
- Bounded text extraction (3,500 characters) for local Ollama context limits (`num_ctx`).

### B. Screen Vision & Visual Reasoning (`vision/screen_analyzer.py`)
- On-demand screen capture with bounded resizing (max 1024px dimension) to protect GPU memory.
- Multimodal visual reasoning via local vision models (e.g. `llava:latest`).

### C. Model Context Protocol (MCP) Client Bridge (`mcp_client/bridge.py`)
- Full JSON-RPC 2.0 client bridge connecting to external MCP servers over STDIO.
- Automatically discovers external tools and registers them into J.A.R.V.I.S.'s `ToolRegistry`.

### D. Hardware Lab & Embedded Engineering (`hardware_lab/embedded_tools.py`)
- Active COM/serial port discovery and monitoring.
- Offline pinout, bus mapping, and electrical specifications index for ESP32, ESP8266, Arduino Uno, Raspberry Pi Pico, and STM32 BluePill.
- Sandboxed firmware flashing helpers (`esptool.py` / `avrdude`).

### E. Repo Sentinel (`sentinel/repo_sentinel.py`)
- Read-only Git status monitoring: branch tracking, uncommitted diffs, and recent commit history without shell injection.

---

## 9. Manual Windows Verification Checklist

| Test Item | Command / Trigger | Expected Result |
| :--- | :--- | :--- |
| **Full System Diagnostics** | `python main.py --doctor` | All critical checks report `[PASS]` |
| **Launch Modern HUD** | `python Start_JARVIS.pyw` | Dark Cyan HUD appears with arc reactor & telemetry |
| **Stop / Barge-In** | Click `⏹ STOP` or press `Esc` | Immediately halts streaming and speech |
| **Windows Command Prompt** | Type `open cmd` | Opens a visible interactive Command Prompt console |
| **Windows Clock App** | Type `open clock` | Launches Windows Clock via `ms-clock:` |
| **Windows Task Manager** | Type `task manager` | Opens `taskmgr.exe` without error |
| **Hardcoded Spotify Play** | Type `play Starboy` | Focuses Spotify, searches for Starboy, and starts playback |
| **Sandbox Guardrail Toggle** | Click `SANDBOX` button | Switches between `ON (Guarded)` and `OFF (Unrestricted)` |
| **Voice Lock Toggle** | Type `enable voice lock` | Activates biometric speaker gating |
| **Playwright Web Search** | Type `search for AI news` | Returns live search summaries with source citations |
| **Hardware Lab Pinout** | Type `esp32 pinout` | Displays ESP32 voltage, I2C, SPI, UART, and ADC pins |
| **Repo Git Status** | Type `git status` | Returns branch name and modified file count |

