# J.A.R.V.I.S. 2.0 — Hybrid AI Architecture

J.A.R.V.I.S. 2.0 combines local Ollama models and cloud OpenRouter/OpenAI-compatible models under a single `ModelOrchestrator` (`core/models/orchestrator.py`) and `HybridRouter` (`core/models/hybrid_router.py`).

## Routing Modes (`HybridRoutingMode`)
1. **`local_first` (Default):** Prefers local Ollama; uses cloud only if local is unavailable and privacy/budget checks pass.
2. **`cloud_first`:** Prefers the configured cloud model when online and within budget; falls back to local Ollama on error/timeout/rate-limit.
3. **`automatic_hybrid`:** Routes heavy/complex non-sensitive tasks to cloud when within budget, while keeping fast and privacy-sensitive tasks local.
4. **`offline_only`:** Strictly local Ollama only; never sends requests to cloud adapters.
5. **`manual`:** Uses the user-selected `manual_model` (still subject to privacy and budget guards if cloud).

## Privacy & Cost Guardrails
- **Privacy Sensitivity (`is_privacy_sensitive`):** Prompts containing local file paths (`C:\Users\...`), credential keywords (`.ssh`, `.aws`, `.env`, `password`, `api_key`), or `LocalMemory` context (`contains_local_memory=True`) are **blocked from cloud routing** unless `cloud_consent_cb` explicitly approves.
- **Session Cost Budget:** `HybridRouter` tracks `session_cost_usd` from `ModelCapability` token pricing. Once `session_cost_usd >= max_session_cost_usd`, cloud routing is blocked and requests fall back to local.
- **No Silent Paid Upgrades:** In `cloud/app.py`, free models (`$0.00`) never silently fall back to paid models (`allow_paid_fallback=False`).

## Behavioral Differences: Local vs. Cloud
Local 7B models (`qwen2.5-coder:7b`) run offline with zero API cost and sub-second TTFT in GPU VRAM, whereas cloud models (`liquid/lfm-3-1.7b:free` or larger hosted models) depend on network latency and upstream rate limits (`HTTP 429`). Both share the same `ModelResponse` and `TokenUsage` contract.
