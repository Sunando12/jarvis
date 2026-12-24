# J.A.R.V.I.S. 2.0 — System Architecture

## 1. High-Level Architecture

```mermaid
flowchart TD
    UI[HUD / Voice / Hotkeys] --> ORCH[Orchestrator: main.py]
    ORCH --> SEC[SecurityPolicyEngine & AuditLog]
    ORCH --> TEL[StageProfiler: Correlation IDs & Spans]
    ORCH --> RT[AgentRuntime: Priority Queue & SQLite Checkpoints]

    RT --> A1[ResearchAgent]
    RT --> A2[CodingAgent]
    RT --> A3[SystemsAgent]
    RT --> A4[HardwareAgent]
    RT --> A5[ComputerInteractionAgent]
    RT --> A6[PlanningAgent]
    RT --> A7[VerificationAgent]

    A1 --> RES[ResearchEngine: Multi-Source & Provenance]
    ORCH --> MOD[ModelOrchestrator: Capability Registry & Adapters]
    MOD --> OLL[OllamaAdapter]
    MOD --> OAI[OpenAICompatibleAdapter]

    ORCH --> MEM[LocalMemory: SQLite FTS5 + Local Vectors + TTL]
    A4 --> HW[HardwareLab: Pinouts, Firmware Analysis, Serial]
    A5 --> GUI[GUIController & ScreenAnalyzer]
    ORCH --> MCP[Hardened MCPClientBridge]
```

## 2. Core Subsystems

| Subsystem | Package / Module | Responsibility |
| :--- | :--- | :--- |
| **Agent Runtime** | `core/runtime/` | Priority-scheduled execution, SQLite WAL checkpoints, hierarchical `CancellationToken`, retries, timeouts |
| **Specialized Agents** | `core/agents/` | 7 single-responsibility agents (`Research`, `Coding`, `Systems`, `Hardware`, `ComputerInteraction`, `Planning`, `Verification`) |
| **Security Architecture** | `core/security/` | Least-privilege `SecurityPolicyEngine`, `SandboxedSubprocessRunner` (`shell=False`), SSRF/path guards, `SecurityAuditLog` |
| **Memory Architecture** | `memory_store.py`, `core/memory/` | SQLite WAL + FTS5 + 256-dim deterministic local embeddings, episodic/procedural/preference layers, consolidation, evals |
| **Model Orchestration** | `core/models/`, `llm_brain.py`, `router/` | `ModelCapabilityRegistry`, `OllamaAdapter`, `OpenAICompatibleAdapter`, token accounting, structured JSON repair |
| **Research Engine** | `core/research/` | Multi-source evidence gathering, conflict detection, provenance tracking, claim verification |
| **Hardware Lab** | `hardware_lab/embedded_tools.py` | Pinouts (ESP32, Arduino, STM32, Pico), protocol guides, ELF/HEX/C analysis, serial snapshot, gated flashing |
| **Vision** | `vision/screen_analyzer.py` | On-demand capture, sensitive-window privacy guard, frame-diff change detection, UI/OCR context |
| **MCP & Plugins** | `mcp_client/bridge.py`, `plugins/` | Async stdout/stderr-drained STDIO JSON-RPC 2.0, per-request timeouts, untrusted server policies |
| **Observability** | `core/telemetry.py`, `logging_setup.py` | Correlation IDs, stage spans, metrics, error classification, rotated JSONL logs |
