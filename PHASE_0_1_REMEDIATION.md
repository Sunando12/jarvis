# Phase 0 & Phase 1 Remediation Report

**Repository:** `<PROJECT_ROOT>`  
**Date:** 2026-12-24  

---

## 1. Files Changed in This Remediation Pass
- `core/agents/specialized.py` — Wired `SecurityPolicyEngine`, `ToolRegistry`, and fail-closed `confirm_cb` into `ComputerInteractionAgent.execute()`.
- `core/runtime/executor.py` — Added `TaskContext.correlation_id` property.
- `main.py` — Routed `submit()` and `_voice_worker()` through `self.runtime.submit(TaskSpec(...), ...)` (`AgentRuntime`), propagating `correlation_id` to `StageProfiler` and checkpoints, and re-raising exceptions only when `runtime_ctx is not None`.
- `gui_controller.py` — Guarded `_start_menu_cache` reads/writes with `self._cache_lock` in `_find_start_menu_matches()`; added per-step confirmation guard for high-impact sub-steps in `run_macro()`.
- `voice/tts_engine.py` — Replaced plain `bool` `_muted` with atomic `threading.Event` (`_muted_event`) + `_mute_lock` in `toggle_mute()`.
- `memory_store.py` — Added bounded `_doc_cache` (2000 entries) and batched/deferred `_pending_access_counts` (flushed every 25 hits or on `close()`) to eliminate synchronous disk `COMMIT` on every read query; avoided fetching 120KB of `embedding` BLOBs on cache hits.
- `core/memory/embeddings.py` — Added `numpy` ndarray fast-path (and `operator.mul` fallback) in `cosine_similarity()`.
- `tests/test_runtime_and_security.py` — Added `TestComputerInteractionAgentSecurity`, `TestThreadSafetyRemediation`, and improved `test_sandboxed_subprocess_runner` diagnostics.

---

## 2. Priority 1 — Security Validation
- **`ComputerInteractionAgent` Bypass Fixed:** `ComputerInteractionAgent` now validates tool arguments via `ToolRegistry`, checks mode allowlist, evaluates `SecurityPolicyEngine.evaluate_tool(..., actor="computer_interaction_agent", correlation_id=...)`, and enforces `authorize_with_consent()` with a **fail-closed** default (`confirm_cb = lambda _: False`).
- **`GUIController.run_macro()` Guarded:** High-impact macro steps (`close_window`, `delete_focused_item`, `submit_focused_form`, `run_script`, `open_command_prompt`, `flash_firmware`) now require confirmation when `sandbox_mode=True`.
- **Verification:** `TestComputerInteractionAgentSecurity.test_rejects_unlisted_and_unconfirmed_high_impact_tools` proved that:
  1. Unlisted/mode-restricted tools (`open_command_prompt`) are rejected (`gui_executor` call count = 0).
  2. High-impact tools (`press_shortcut`) without approval are rejected (`gui_executor` call count = 0).
  3. High-impact tools with explicit `confirm_cb=lambda _: True` execute (`gui_executor` call count = 1).

---

## 3. Priority 2 — Runtime Integration Results
- `main.py:submit()` now returns a `TaskHandle` from `self.runtime.submit(TaskSpec(..., priority=20))`, and `_voice_worker()` dispatches via `_submit_runtime_task(phrase, priority=10)`.
- `Jarvis.__init__()` starts `self.runtime.start()`; `Jarvis.shutdown()` stops it; `Jarvis.abort()` calls `self.runtime.cancel_all()`.
- `_run(text, runtime_ctx=None)` propagates `runtime_ctx.correlation_id` into `StageProfiler`, writes `routing` checkpoints, and checks `runtime_ctx.check_cancelled()`. Direct callers of `_run(text)` remain 100% backward-compatible.

---

## 4. Priority 3 — Memory Benchmark Comparison (`python benchmarks.py`)
Executed standalone under identical conditions (200 records, 100 queries):

| Benchmark | Before Remediation | After Remediation | Target | Status |
| :--- | :--- | :--- | :--- | :--- |
| Intent Router | 0.0726 ms | 0.0765 ms | `< 2.0 ms` | **PASS** |
| Pydantic Tool Validation | 0.0088 ms | 0.0091 ms | `< 0.5 ms` | **PASS** |
| **Episodic Semantic Memory Retrieval** | **50.347 ms (20 qps)** | **5.025 ms (199 qps)** | **`< 15.0 ms`** | **PASS (~10x faster)** |
| Plan-Before-Act Decomposition | 0.039 ms | 0.035 ms | `< 5.0 ms` | **PASS** |
| Grounding & Calibration | 0.110 ms | 0.020 ms | `< 2.0 ms` | **PASS** |

- **Root Cause Fixed:** Eliminated synchronous SQLite `UPDATE ...` + `commit()` (`fsync`) on every read query and cached pre-converted `float32` `numpy.ndarray` vectors + token sets in `_doc_cache`.

---

## 5. Priority 4 — Thread-Safety Validation
- `GUIController._find_start_menu_matches()` now populates and reads `_start_menu_cache` exclusively inside `self._cache_lock`.
- `TTSEngine._muted` is backed by `threading.Event` (`_muted_event`) with `_mute_lock` around `toggle_mute()`.
- `TestThreadSafetyRemediation.test_concurrent_start_menu_cache_and_tts_mute` ran 6 concurrent worker threads hammering both methods simultaneously with `errors == []`.

---

## 6. Priority 5 — Testing & Tcl/Tk Failure Investigation
- **Direct Python check:** `python -c "import tkinter as tk; r = tk.Tk(); r.destroy()"` succeeded (`TK_OK`), and `<PYTHON_PREFIX>\tcl\tk8.6\ttk\spinbox.tcl` and `tcl8.6\init.tcl` both exist on disk.
- **Isolated `pytest` run (`pytest tests/test_cancellation.py tests/test_hud.py`):** `34 passed, 13 skipped` — **every test in `test_cancellation.py` passed**.
- **Full `pytest` suite (`pytest`):** **`317 passed, 1 failed` in 1112.87s** (with `tests/test_hud.py` skipped).
  - **The 1 Failure:** `tests/test_cancellation.py::TestHUDStopButtonWiring::test_hud_stop_without_handler_does_not_crash` failed with `_tkinter.TclError: Can't find a usable init.tcl ... couldn't read file ".../init.tcl": No error`.
  - **Root Cause (Environment / Test-Runner Lifecycle):** `tests/conftest.py` calls `pythoncom.CoUninitialize()` in an `autouse` fixture after every test. After ~100 tests involving Windows COM/SAPI (`TTSEngine`) and `keyboard` hooks, Tcl/Tk's Windows file/COM initialization in the same process becomes corrupted. This is a **test-runner COM/Tcl environment interaction**, not an application logic defect in `JarvisHUD` or `abort()`.

---

## 7. Priority 6 — Audit of Existing Future-Phase Modules
| Module / Directory | Status | What Is Implemented | What Is Incomplete / Not Yet Wired |
| :--- | :--- | :--- | :--- |
| `core/memory/` | **Implemented & Tested** | `embeddings.py` (256-dim local vectors + numpy cosine), `eval.py` (`evaluate_retrieval` P@K/R@K/MRR). Wired into `memory_store.py`. | Optional Ollama `/api/embeddings` adapter not yet added. |
| `core/models/` | **Implemented & Tested** | `ModelCapabilityRegistry`, `OllamaAdapter`, `OpenAICompatibleAdapter`, `ModelOrchestrator` (token accounting, fallback, structured JSON repair). | Not yet wired as the primary backend of `llm_brain.py` (currently `llm_brain.py` still uses `urllib` directly). |
| `core/research/` | **Implemented & Tested** | `ResearchEngine` (multi-source evidence, provenance, conflict detection, claim verification, JSONL history). | Not yet wired to `PlaywrightPlugin` as a live web provider in `main.py`. |
| `core/agents/` | **Implemented & Tested** | All 7 agents + `AgentDispatcher` on `AgentRuntime`; `ComputerInteractionAgent` now security-gated. | `main.py` submits requests via `AgentRuntime`, but does not yet route intents to the 7 specialized agents via `AgentDispatcher`. |
| `hardware_lab/` | **Implemented & Tested** | Pinouts, `BUS_PROTOCOLS`, `analyze_firmware()`, `read_serial_snapshot()`, `create_project_workspace()`, gated `flash_firmware()`. | New tools (`analyze_firmware`, `flash_firmware`, `read_serial_snapshot`) are not yet registered in `tools/registry.py`. |
| `vision/` | **Implemented & Tested** | `privacy_mode` sensitive-window guard, `compute_frame_diff_ratio()`, `extract_ui_context()`. | UIA control enumeration inside `extract_ui_context()` is stubbed (`controls = []`). |
| `mcp_client/` | **Implemented & Tested** | Non-blocking stdout reader + stderr drain threads, timeouts, JSON-RPC 2.0 ID matching, `MCPServerPolicy`. | `MCPClientBridge` is not yet initialized/registered in `main.py` at startup. |

---

## 8. Remaining Blockers Before Phase 2+
1. **COM/Tcl Test Isolation:** `tests/conftest.py` `CoUninitialize()` causes `tk.Tk()` to fail mid-suite in `test_cancellation.py` (`317 passed, 1 failed`). Needs process/fixture isolation for Tkinter tests or moving `CoUninitialize` out of `autouse` for non-COM tests.
2. **Future-Phase Wiring:** `ModelOrchestrator`, `ResearchEngine`, `AgentDispatcher`, `MCPClientBridge`, and the new `HardwareLab` tools are implemented and unit-tested, but still need to be wired into `main.py` and `tools/registry.py` in their respective phases.
