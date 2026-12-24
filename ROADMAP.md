# J.A.R.V.I.S. 2.0 — Roadmap

## Completed (v2.0)
- Complete codebase audit (`PROJECT_AUDIT.md`) and Phase 0 stabilization.
- Durable `AgentRuntime` with SQLite WAL checkpoints, priority scheduling, retries, timeouts, and hierarchical cancellation.
- 7 specialized agents (`Research`, `Coding`, `Systems`, `Hardware`, `ComputerInteraction`, `Planning`, `Verification`) via `AgentDispatcher`.
- Hybrid `LocalMemory` (SQLite FTS5 + 256-dim local vector embeddings + provenance + TTL + consolidation + CRUD + retrieval evals).
- Provider-independent `ModelOrchestrator` with `OllamaAdapter`, `OpenAICompatibleAdapter`, capability registry, token accounting, and structured JSON repair.
- Evidence-aware `ResearchEngine` with conflict detection and claim verification.
- `HardwareLab` expansion (UART/SPI/I2C/GPIO/ADC/PWM guides, ELF/HEX/C firmware analysis, serial snapshot, project workspace, confirmation-gated flashing).
- Privacy-guarded `ScreenAnalyzer` with frame-diff change detection.
- Hardened `MCPClientBridge` (non-blocking reader, stderr drain thread, request timeouts, untrusted server policies).
- `SecurityPolicyEngine`, `SandboxedSubprocessRunner`, and rotated `SecurityAuditLog`.

## Next Iterations
- Live `OpenTelemetry` OTLP exporter adapter for `StageProfiler`.
- Optional C++/Rust native extension for high-volume vector/audio DSP kernels (only where benchmarks justify migration).
- Interactive HUD panels for Memory Inspector, Research History, and Hardware Serial Monitor.
