# J.A.R.V.I.S. 2.0 — Performance & Benchmark Methodology

## 1. Benchmark Suite (`benchmarks.py`)
Run with:
```bash
python benchmarks.py
```

### Methodology
- Warmup iterations (`min(5, iterations)`) precede timing via `time.perf_counter()`.
- Each pipeline stage is isolated and measured for mean latency (ms) and throughput (ops/sec):
  1. **Intent Router:** Batch of 9 representative queries x 200 iterations (Target: `< 2.0 ms/query`).
  2. **Pydantic Tool Validation:** Batch of 5 valid registered tool schemas x 500 iterations (Target: `< 0.5 ms/call`).
  3. **Hybrid Memory Retrieval:** 200 SQLite WAL + FTS5 + 256-dim vector records x 100 queries (Target: `< 15.0 ms/query`).
  4. **Task Planner Decomposition:** Multi-clause prompt decomposition x 300 iterations (Target: `< 5.0 ms/plan`).
  5. **Grounding & Uncertainty Calibration:** Action + factual verification pair x 500 iterations (Target: `< 2.0 ms/check`).

## 2. Observability & Runtime Telemetry (`core/telemetry.py`)
- Every request generates a 12-character `correlation_id` and per-stage `span_id`s.
- Structured JSONL events are written to `logs/telemetry.jsonl` with automatic 5 MB log rotation and secret redaction.
- Model token usage (`prompt_tokens`, `completion_tokens`) and rolling latency histories are tracked by `ModelOrchestrator`.
