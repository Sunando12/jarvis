# J.A.R.V.I.S. 2.0 — Cloud Architecture

## 1. Topology
```mermaid
flowchart LR
    M[Phone / Browser] -->|HTTPS + WSS| API[FastAPI Cloud Backend: cloud/app.py]
    API --> ORCH[ModelOrchestrator + HybridRouter]
    ORCH -->|Free/Configured API| OR[OpenRouter API]
    API --> DB[(Cloud SQLite WAL: cloud/db.py)]
    LAP[Windows Laptop: device_bridge_client.py] -->|Outbound WSS + Token| API
    LAP --> OLL[Local Ollama + GUIController + SecurityPolicyEngine]
```

## 2. Design Principles
- **Laptop-Independent Availability:** Cloud backend serves authenticated web/mobile clients via OpenRouter even when the Windows laptop is powered off.
- **Zero Inbound Ports on Laptop:** The Windows machine initiates an **outbound** WebSocket connection (`cloud/device_bridge_client.py`) to `/ws/device/{device_id}` and enforces local `SecurityPolicyEngine` + consent before executing any remote task.
- **Strict Memory Isolation:** `CloudDatabase` (`cloud_memories`) is isolated per `user_id` and completely separate from local `LocalMemory`; syncing requires explicit `consent=true`.
- **Single Orchestrator:** Reuses `ModelOrchestrator` and `HybridRouter` from `core/models/`.
