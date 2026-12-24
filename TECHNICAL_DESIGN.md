# J.A.R.V.I.S. 2.0 — Technical Design

## 1. Durable Agent Runtime (`core/runtime/`)
- **Task Lifecycle:** `PENDING -> QUEUED -> RUNNING -> (RETRYING) -> COMPLETED | FAILED | CANCELLED | TIMED_OUT`.
- **Priority Scheduling:** Min-heap `(priority, sequence_id, ...)` ensures critical tasks preempt background work while preserving FIFO ordering within equal priorities.
- **Checkpointing & Crash Recovery:** `CheckpointStore` persists task records and intermediate step checkpoints to SQLite WAL (`data/runtime_checkpoints.sqlite3`). `recover_incomplete_tasks()` surfaces tasks left in active states after an unexpected termination.
- **Hierarchical Cancellation:** `CancellationToken` propagates `cancel()` from parent tokens to all child tokens atomically.

## 2. Hybrid Memory & Retrieval (`memory_store.py`, `core/memory/`)
- **Storage:** Single local SQLite WAL database with `preferences`, `events`, `events_fts` (FTS5), and `chat_history`.
- **Local Vector Embeddings (`core/memory/embeddings.py`):** 256-dimensional feature-hashed token + character-trigram normalized vectors packed as little-endian float32 BLOBs (`<256f`). Runs offline in sub-millisecond time without GPU contention.
- **Hybrid Ranking:** Combines FTS5 BM25 match bonus, token overlap, cosine similarity, recency decay, and confidence weighting while filtering expired (`expires_at <= now`) entries.
- **Consolidation:** `consolidate()` purges expired records and deduplicates near-identical memories above a cosine similarity threshold (default `0.96`).

## 3. Provider-Independent Model Orchestration (`core/models/`)
- **Adapters:** `ModelAdapter` abstracts `generate()`, `stream()`, and `health_check()` across `OllamaAdapter` and `OpenAICompatibleAdapter`.
- **Context Budgeting:** `ModelOrchestrator.estimate_tokens()` bounds `num_ctx` to `min(capability.context_window, max(4096, est + 1024))` to prevent excessive VRAM reservation.
- **Structured Output Validation:** `generate_structured()` validates model output against a Pydantic v2 schema and issues one automated repair prompt if JSON parsing or validation fails.

## 4. Architectural Decision Records (Summary)
1. **Shared `ActionResult` in `core/contracts.py`:** Decouples headless subsystems (`hardware_lab`, `mcp_client`, `vision`, `sentinel`, `plugins`) from Windows GUI imports (`pyautogui`, `pygetwindow`).
2. **Thread-Driven Non-Blocking MCP Transport:** Uses dedicated `stdout` reader and `stderr` drain daemon threads instead of synchronous `readline()` so hung servers or verbose stderr never deadlock the orchestrator.
3. **Deterministic-First Agents:** Systems, Hardware, Code Search, and Planning decomposition execute deterministically before invoking LLM reasoning.
