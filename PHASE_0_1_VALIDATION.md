# Phase 0 & Phase 1 Engineering Validation Report

**Repository:** `<PROJECT_ROOT>`  
**Validation Date:** 2026-12-24  
**Baseline Commit:** `bc9070d Initial commit: J.A.R.V.I.S. local assistant`  

---

## 1. File Inventory (Modified, Created, Deleted)

### Modified Tracked Files (17)
- `README.md` — Updated header and documentation links for J.A.R.V.I.S. 2.0.
- `benchmarks.py` — Fixed tool validation sample names (`open_application`, `type_in_focused_app`, `run_script`) and added `mem.close()` before DB cleanup.
- `core/doctor.py` — Changed Whisper STT check to non-intrusive `stt.is_available()` instead of loading C++ model weights in diagnostics.
- `core/macro_engine.py` — Fixed broken `get_system_telemetry` macro step to `system_info` and pruned finished timers.
- `core/telemetry.py` — Added `correlation_id`, `span_id`, `ErrorCategory` classification, `record_metric()`, secret redaction, and 5 MB log rotation.
- `gui_controller.py` — Replaced `_abort` bool with `threading.Event`, eliminated `shell=True`, decoupled `ActionResult` to `core/contracts.py`, added per-step confirmation guard in `run_macro()`.
- `hardware_lab/embedded_tools.py` — Removed `shell=True`, added `BUS_PROTOCOLS`, `explain_protocol()`, `analyze_firmware()`, `read_serial_snapshot()`, `create_project_workspace()`, and confirmation-gated `flash_firmware()`.
- `llm_brain.py` — Added optional `tools` parameter to `OllamaBrain.chat()` so `ToolRegistry` schemas can be injected as the single source of truth.
- `logging_setup.py` — Deduplicated `HUDLogHandler` on repeated `setup_logging()` calls.
- `main.py` — Added missing `Path` and `Optional` imports, wired `SecurityPolicyEngine`, `AgentRuntime`, unified `ToolRegistry.get_ollama_tool_schemas()`, voice-sandbox-disable protection, and `ErrorCategory` telemetry.
- `mcp_client/bridge.py` — Replaced blocking `stdout.readline()` / un-drained `stderr=PIPE` with dedicated reader/stderr-drain threads, request timeouts, JSON-RPC 2.0 ID matching, and `MCPServerPolicy`.
- `memory_store.py` — Added `self._lock` to unlocked reads, SQLite FTS5 + triggers, 256-dim local vector embeddings, procedural memory, TTL expiration, consolidation, and CRUD APIs.
- `requirements.txt` — Added missing runtime/test dependencies (`pydantic`, `psutil`, `nvidia-ml-py`, `numpy`, `scipy`, `sounddevice`, `faster-whisper`, `pyserial`, `Pillow`, `pywin32`, `pytest`).
- `sentinel/repo_sentinel.py` — Added missing `Tuple` import.
- `tests/test_hud.py` — Added `SkipTest` guard when local Python Tcl/Tk runtime (`ttk/spinbox.tcl`) is broken.
- `tools/registry.py` — Added `list_tools()`, `get_ollama_tool_schemas()`, and expanded `HIGH_IMPACT_TOOLS`.
- `vision/screen_analyzer.py` — Added `privacy_mode` sensitive-window guard, `compute_frame_diff_ratio()`, and `extract_ui_context()`.

### Created Untracked Files & Directories
- **Core Packages:** `core/contracts.py`, `core/runtime/` (`__init__.py`, `models.py`, `checkpoints.py`, `executor.py`), `core/security/` (`__init__.py`, `audit_log.py`, `policy.py`, `subprocess_runner.py`), `core/memory/` (`__init__.py`, `embeddings.py`, `eval.py`), `core/models/` (`__init__.py`, `registry.py`, `adapters.py`, `orchestrator.py`), `core/research/` (`__init__.py`, `engine.py`), `core/agents/` (`__init__.py`, `base.py`, `specialized.py`, `dispatcher.py`).
- **Tests:** `tests/test_runtime_and_security.py`, `tests/test_memory_and_models.py`, `tests/test_agents_and_research.py`, `tests/test_phase4_subsystems.py`.
- **Documentation:** `PROJECT_AUDIT.md`, `ARCHITECTURE.md`, `TECHNICAL_DESIGN.md`, `SECURITY.md`, `PERFORMANCE.md`, `TESTING.md`, `ROADMAP.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `PHASE_0_1_VALIDATION.md`.

### Deleted Files
- None (only untracked leftover `temp_bench_mem.db` from the pre-audit `benchmarks.py` run was removed).

---

## 2. Architectural Changes Summary
- **Decoupled Contracts (`core/contracts.py`):** `ActionResult` is no longer owned by `gui_controller.py`, decoupling headless modules (`hardware_lab`, `mcp_client`, `vision`) from GUI dependencies.
- **Unified Tool Schemas:** `ToolRegistry.get_ollama_tool_schemas()` now exports Pydantic schemas dynamically to `OllamaBrain.chat()`, eliminating drift between `llm_brain.TOOL_SCHEMAS` and `tools/registry.py`.
- **Durable Runtime (`core/runtime/`):** Priority-scheduled `ThreadPoolExecutor` backed by SQLite WAL `CheckpointStore` and hierarchical `CancellationToken`s.
- **Least-Privilege Security (`core/security/`):** Centralized `SecurityPolicyEngine`, `SandboxedSubprocessRunner` (`shell=False`), and rotated `SecurityAuditLog`.

---

## 3. Durable Execution, Cross-Process SQLite Checkpoints, Cancellation, Timeouts & Recovery
Verified via **non-mocked cross-process integration script** (`verify_phase0_1.py`) executing two separate Python subprocesses against the same on-disk SQLite WAL database:
- **Process 1:**
  - Submitted `cp_job` (`correlation_id="corr-p1-001"`): wrote checkpoints `1` and `2`, transitioned `QUEUED -> RUNNING -> COMPLETED`.
  - Submitted `retry_job` (`RetryPolicy(max_attempts=3)`): failed twice, transitioned through `RETRYING`, succeeded on `attempt == 3`.
  - Submitted `to_job` (`timeout_s=0.1` sleeping `0.5s`): transitioned to `TaskState.TIMED_OUT`.
  - Submitted `cancel_job` with `CancellationToken`: `tok.cancel()` propagated and transitioned task to `TaskState.CANCELLED`.
  - Persisted simulated mid-flight crash record `crash-001` (`TaskState.RUNNING`, checkpoint `step_index=3`, `progress=60`).
- **Process 2 (separate Python interpreter restart):**
  - Re-opened `CheckpointStore` from disk, loaded `crash-001` (`RUNNING`) and its latest checkpoint (`step_index=3, progress=60`).
  - `AgentRuntime.recover_incomplete_tasks()` returned `[crash-001]`.
  - Re-submitted `crash-001` resuming from `step_index=3`, wrote checkpoint `4` (`progress=100`), and reached `TaskState.COMPLETED`.
- **Observed Output:** `CROSS_PROCESS_VERIFIED: audit_events=2, telemetry_events=1, corr_id=corr-sec-99` (exit code `0`).

---

## 4. Security Policy Enforcement, Audit Logs & Identified Gaps
- **Enforced Pathways:**
  - `main.py` direct `IntentRouter` tool execution calls `self.security.evaluate_tool(...)` and `self.security.authorize_with_consent(...)`.
  - `main.py` LLM planner tool loop calls `self.security.evaluate_tool(...)` and `self.security.authorize_with_consent(...)`.
  - `main.py:toggle_sandbox(..., source="voice")` blocks voice-triggered sandbox disabling via `self.security.can_toggle_sandbox(False, source="voice")`.
  - `gui_controller.py:run_macro()` now enforces per-step confirmation for high-impact sub-steps when `sandbox_mode=True`.
  - `SandboxedSubprocessRunner` enforces `shell=False` and logs every execution to `SecurityAuditLog`.
- **Audit Logging:** Verified non-mocked `SecurityAuditLog` writes JSONL records with `timestamp`, `correlation_id`, `actor`, `action`, `risk_level`, `decision`, `reason`, and `redact_secrets()` masking.
- **Remaining Gaps (Documented Honestly):**
  1. `ComputerInteractionAgent` in `core/agents/specialized.py` delegates to `gui_executor` directly and does not yet invoke `SecurityPolicyEngine` itself when used outside `main.py`.
  2. `main.py._run()` still runs on a `threading.Thread` spawned by `submit()` rather than dispatching through `AgentRuntime.submit()` (planned for runtime unification).

---

## 5. Correlation ID Propagation & Thread-Safety Review
- **Correlation IDs:** `StageProfiler` generates `correlation_id` per request in `main.py`, passes it to `SecurityPolicyEngine.evaluate_tool()` and `authorize_with_consent()`, and writes it to `logs/telemetry.jsonl`. `TaskSpec` and `TaskRecord` persist `correlation_id` in SQLite.
  - **Gap:** `AgentRuntime._execute_task()` does not yet automatically emit `StageProfiler` events, so runtime-only tasks only persist `correlation_id` in SQLite unless the caller also flushes `StageProfiler`.
- **Thread-Safety & Race Conditions:**
  - Fixed unlocked reads in `memory_store.py` (`get_all_user_facts`, `retrieve_semantic_context`).
  - Replaced plain `bool` `GUIController._abort` with `threading.Event` and added `self._cache_lock`.
  - Fixed MCP STDIO deadlock/lock-holding in `mcp_client/bridge.py`.
  - **Remaining:** `GUIController._start_menu_cache` is populated lazily without acquiring `self._cache_lock` in `_find_start_menu_matches()`, and `TTSEngine._muted` is a plain `bool`.

---

## 6. Complete `pytest` Suite Results (Actual Execution)
Command: `pytest` (run after all edits)
- **Result:** **`315 passed, 1 failed`** in `331.47s` (plus 7 skipped in `tests/test_hud.py` due to missing local `ttk/spinbox.tcl`).
- **Actual Failure:**
  - `FAILED tests/test_cancellation.py::TestHUDStopButtonWiring::test_hud_stop_without_handler_does_not_crash`
  - Error: `_tkinter.TclError: invalid command name "tcl_findLibrary"` at `hud_modern.py:82` (`self.root = tk.Tk()`).
  - Cause: Broken local Python 3.11 Tcl/Tk installation (same root cause as the 7 skipped tests in `tests/test_hud.py`).
- **Mocked vs. Real Note:** `test_actions.py`, `test_sandbox.py`, `test_vision.py`, and `test_hardware_lab.py` use `unittest.mock` for Win32 GUI/hardware calls. Real non-mocked integration is covered by `test_runtime_and_security.py` (`SandboxedSubprocessRunner`, SQLite `CheckpointStore`), `test_memory_and_models.py` (SQLite FTS5), `test_phase4_subsystems.py` (real STDIO MCP Python subprocess), and `verify_phase0_1.py` (cross-process restart).

---

## 7. Benchmark Suite Results (`python benchmarks.py`)
Executed standalone (after all edits, no concurrent `pytest` load):
1. **Intent Router:** `0.0726 ms/query` | `13,779 queries/sec` | Target `< 2.0 ms`: **[PASS]**
2. **Pydantic Tool Validation:** `0.0088 ms/call` | `114,247 validations/sec` | Target `< 0.5 ms`: **[PASS]**
3. **Episodic Semantic Memory Retrieval (200 records):** `50.347 ms/query` | `20 queries/sec` | Target `< 15.0 ms`: **[FAIL]**
   - **Root Cause:** `memory_store.py:retrieve_semantic_context()` executes `UPDATE events SET access_count = access_count + 1` + `self._connection.commit()` (synchronous NTFS disk flush) on every read query, plus Python `struct.unpack` over 120 256-float BLOBs.
4. **Plan-Before-Act Task Decomposition:** `0.079 ms/plan` | `12,592 plans/sec` | Target `< 5.0 ms`: **[PASS]**
5. **Grounding & Uncertainty Calibration:** `0.110 ms/check` | `9,106 checks/sec` | Target `< 2.0 ms`: **[PASS]**

---

## 8. Git Diff Inspection & Unintended Changes
- Inspected `git status --short` and `git diff --stat`:
  - **Scope Note:** Phases 2, 3, 4, and 5 files (`core/memory/`, `core/models/`, `core/research/`, `core/agents/`, `hardware_lab/`, `vision/`, `mcp_client/`, and documentation `.md` files) are already present in the working tree from the earlier multi-phase pass.
  - **Unintended Side Effect Found & Fixed:** Earlier `benchmarks.py` left `temp_bench_mem.db` untracked; fixed by calling `mem.close()` and deleting the file.
  - **Line-Ending Warnings:** Git reports LF-to-CRLF warnings on Windows for the 17 modified files (no functional impact).
