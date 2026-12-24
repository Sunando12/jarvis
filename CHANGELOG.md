# Changelog

## [2.1.0] — 2026-12-25
### Added
- **HUD AI Provider & Model Selector (`hud_modern.py`, `hud_ui.py`, `main.py`):** Visible `LOCAL` / `ONLINE` / `AUTO` mode buttons, live model dropdown, `LOCAL` / `ONLINE` / `AUTO` / `OFFLINE` / `ERROR` status badge, actual-provider readout, and persisted preferences (`data/model_preferences.json`).
- **Strict Provider Mode (`core/models/hybrid_router.py`, `core/models/orchestrator.py`, `llm_brain.py`):** Added `strict_provider` enforcement and `stream_hybrid()` so `LOCAL` never silently falls back to cloud and `ONLINE` never silently falls back to local.
- **Spotify Web API Integration (`core/integrations/spotify.py`):** Added OAuth 2.0 PKCE (`SpotifyAuthManager`), device discovery, track/album search, play/pause/resume/next/previous/volume/status (`SpotifyClient`), `spotify_playback` & `spotify_status` tools, and `JARVIS_SPOTIFY_CLIENT_ID` / `JARVIS_SPOTIFY_REDIRECT_URI` templates in `.env.example`.
- **Screen Capture & Vision Separation (`vision/screen_analyzer.py`, `tools/schemas.py`, `tools/registry.py`):** Added Win32 multi-monitor enumeration (`list_monitors`), selected monitor/window capture (`capture_screenshot`), privacy consent gates (`require_consent`/`confirm_cb`), Ollama vision-model auto-detection (`detect_installed_vision_model`), and explicit `visual_understanding` flag distinct from UIA.
- **Capability & HUD Switching Test Suites:** Added `tests/test_capabilities_audit.py` and `tests/test_hud_model_switching.py`.

### Fixed
- **Inline Secret Redaction (`core/security/audit_log.py`):** `redact_secrets()` now scrubs inline `sk-or-v1-...`, `sk-...`, and `Bearer ...` tokens in error strings as well as dict keys.
- **Natural-Language Intent Routing (`intent_router.py`, `main.py`):** Fixed action/screen/Spotify queries falling into `chat_conversation`, added `clarify` route for ambiguous bare commands, and wired `TaskPlanner` multi-step plans into `llm_planner`.
- **GitHub Publication Hygiene:** Updated `origin` remote to `https://github.com/Sunando12/jarvis.git` and removed tracked `outputs/*.vbs` and `outputs/Start_JARVIS.pyw` launchers containing local paths from the Git index.

## [2.0.0] — 2026-12-19
### Added
- `PROJECT_AUDIT.md`, `ARCHITECTURE.md`, `TECHNICAL_DESIGN.md`, `SECURITY.md`, `PERFORMANCE.md`, `TESTING.md`, `ROADMAP.md`, `CONTRIBUTING.md`.
- `core/runtime/`: Durable `AgentRuntime`, `CheckpointStore` (SQLite WAL), `CancellationToken`, `RetryPolicy`, priority queue.
- `core/agents/`: 7 specialized agents + `AgentDispatcher`.
- `core/security/`: `SecurityPolicyEngine`, `SandboxedSubprocessRunner`, `SecurityAuditLog` with secret redaction.
- `core/memory/` & upgraded `memory_store.py`: SQLite FTS5 + 256-dim local vector embeddings, procedural memory, TTL, consolidation, CRUD, and `evaluate_retrieval` precision/recall/MRR harness.
- `core/models/`: `ModelCapabilityRegistry`, `OllamaAdapter`, `OpenAICompatibleAdapter`, `ModelOrchestrator` with token accounting and structured output repair.
- `core/research/`: `ResearchEngine` with multi-source evidence, provenance, conflict detection, and history.
- `core/contracts.py`: Decoupled `ActionResult`.

### Fixed
- Missing `Path` and `Optional` imports in `main.py` that silently disabled plugin discovery.
- Missing `ToolRegistry.list_tools()` in `tools/registry.py` and broken `get_system_telemetry` macro in `core/macro_engine.py`.
- Unlocked SQLite reads in `memory_store.py` and unclosed DB handle in `benchmarks.py`.
- Removed `shell=True` calls in `gui_controller.py` and `hardware_lab/embedded_tools.py`.
- Fixed MCP STDIO deadlock/hang risks in `mcp_client/bridge.py` via dedicated reader/stderr-drain threads and timeouts.
- Blocked voice-triggered sandbox disabling.
