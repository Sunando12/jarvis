# J.A.R.V.I.S. 2.0

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/Sunando12/jarvis/blob/main/LICENSE)
[![CI](https://img.shields.io/badge/CI-GitHub%20Actions-blue.svg)](.github/workflows/ci.yml)
[![Local AI: Ollama](https://img.shields.io/badge/Local%20AI-Ollama-black.svg)](https://ollama.com/)
[![Cloud AI: OpenRouter](https://img.shields.io/badge/Cloud%20AI-OpenRouter-7c3aed.svg)](https://openrouter.ai/)

**J.A.R.V.I.S. 2.0** is a local-first, hybrid AI systems engineering platform and personal assistant. It combines a Windows desktop command-center HUD, voice interaction, least-privilege automation, a durable SQLite-checkpointed agent runtime, hybrid local+cloud LLM orchestration (Ollama + OpenRouter), embedded hardware tooling, MCP client support, and a FastAPI + WebSocket cloud backend with a mobile-friendly web interface.

---

## Vision & Design Philosophy
- **Local-First & Privacy-Preserving:** Everyday reasoning, personal memory, and desktop automation stay on your machine via local Ollama and SQLite WAL.
- **Hybrid When You Want It:** Seamlessly routes across local Ollama and OpenRouter cloud models with explicit privacy consent and hard session spending limits.
- **Accessible Anywhere (When Cloud Backend Is Hosted):** A portable FastAPI + WebSocket backend (`cloud/app.py`) serves desktop and mobile browsers, while your Windows laptop connects outbound (`cloud/device_bridge_client.py`) without exposing local ports.

---

## System Architecture

```mermaid
flowchart TD
    subgraph Client["User Interfaces"]
        HUD["Windows Dark-Cyan HUD (hud_modern.py)"]
        VOICE["Voice Pipeline (faster-whisper + Kokoro/SAPI)"]
        WEB["Mobile & Desktop Web UI (cloud/static/index.html)"]
    end

    subgraph Core["J.A.R.V.I.S. Core & Runtime"]
        ORCH["Orchestrator (main.py) / Cloud API (cloud/app.py)"]
        SEC["SecurityPolicyEngine & AuditLog (core/security/)"]
        RT["AgentRuntime & SQLite Checkpoints (core/runtime/)"]
        AGENTS["7 Specialized Agents (core/agents/)"]
    end

    subgraph AI["Hybrid AI & Memory"]
        MOD["ModelOrchestrator + HybridRouter (core/models/)"]
        OLL["Local Ollama (qwen2.5-coder:7b)"]
        OR["OpenRouter Cloud API"]
        MEM["LocalMemory FTS5 + Vectors (memory_store.py)"]
        CDB["CloudDatabase (cloud/db.py)"]
    end

    subgraph Ext["Subsystems"]
        HW["HardwareLab (hardware_lab/)"]
        VIS["ScreenAnalyzer UIA (vision/)"]
        MCP["Hardened MCPClientBridge (mcp_client/)"]
        RES["ResearchEngine (core/research/)"]
    end

    HUD & VOICE --> ORCH
    WEB -->|HTTPS / WSS| ORCH
    ORCH --> SEC --> RT --> AGENTS
    ORCH --> MOD
    MOD --> OLL
    MOD --> OR
    RT --> MEM
    ORCH --> CDB
    AGENTS --> HW & VIS & MCP & RES
```

---

## Core Capabilities

| Subsystem | Highlights | Key Modules |
| :--- | :--- | :--- |
| **Hybrid AI & HUD Controls** | `ModelOrchestrator` + `HybridRouter` (`LOCAL` / `ONLINE` / `AUTO` live HUD switcher, `local_first`, `cloud_first`, `automatic_hybrid`, `offline_only`, `manual`), privacy & cost guards | `core/models/`, `llm_brain.py`, `hud_modern.py` |
| **Durable Agent Runtime** | Priority queue, SQLite WAL checkpoints, crash recovery, retries, timeouts, hierarchical `CancellationToken` | `core/runtime/` |
| **7 Specialized Agents** | `Research`, `Coding`, `Systems`, `Hardware`, `ComputerInteraction`, `Planning`, `Verification` | `core/agents/` |
| **Advanced Memory** | Semantic, episodic, procedural, and preference layers; FTS5 + 256-dim local vectors; TTL; consolidation; P@K/R@K evals | `memory_store.py`, `core/memory/` |
| **Research Engine** | Multi-source synthesis (local code, memory, Playwright web), provenance, conflict detection, citations | `core/research/` |
| **Security Architecture** | Least-privilege `SecurityPolicyEngine`, `shell=False` subprocess runner, SSRF/path guards, rotated JSONL audit log | `core/security/` |
| **Hardware Lab** | ESP32, Arduino, STM32, Raspberry Pi Pico pinouts; UART/SPI/I2C/GPIO/ADC/PWM guides; ELF/HEX/C analysis; gated flashing | `hardware_lab/` |
| **Vision, Spotify & MCP** | Multi-monitor/window screenshot capture, consent-gated local vision model auto-detection vs. Windows UIA; Spotify OAuth 2.0 PKCE + Web API playback; async untrusted MCP bridge | `vision/`, `core/integrations/spotify.py`, `mcp_client/` |
| **Voice Pipeline** | `faster-whisper` local STT, wake-word + follow-up window, sentence-streaming TTS (`Kokoro` / Windows `SAPI` / `pyttsx3`), barge-in | `voice/`, `audio_io.py` |
| **Cloud & Mobile Backend** | FastAPI `/api/v1/*`, WebSocket streaming, `scrypt` auth, multi-device sessions, outbound Windows bridge, responsive Web UI | `cloud/`, `Dockerfile` |

---

## Technology Stack
- **Language:** Python 3.11+
- **AI & Inference:** Ollama (local), OpenRouter / OpenAI-compatible HTTP + SSE streaming
- **Cloud Backend & UI:** FastAPI, Uvicorn, WebSockets, responsive HTML/CSS/JS; Tkinter (Windows HUD)
- **Storage & Search:** SQLite WAL + FTS5 + NumPy 256-dim embeddings
- **Validation & Testing:** Pydantic v2, Pytest (`unit`, `integration`, `security`, `stress`)

---

## Quick Start (Beginner-Friendly)

See the full step-by-step guide in **[docs/INSTALLATION.md](docs/INSTALLATION.md)** (Windows 10/11 PowerShell, Linux, macOS).

```bash
# 1. Clone the repository
git clone https://github.com/Sunando12/jarvis.git
cd jarvis

# 2. Create & activate a virtual environment (Windows PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
pip install -r requirements-cloud.txt          # Portable cloud/core/test dependencies
# pip install -r requirements.txt              # Optional: full Windows desktop HUD, voice & automation

# 4. Configure environment
cp .env.example .env                           # Edit .env with your Ollama/OpenRouter settings

# 5. Verify installation & run portable tests
python main.py --doctor
pytest tests/test_phase7_cloud.py
pytest tests/test_runtime_and_security.py tests/test_memory_and_models.py tests/test_openrouter_integration.py tests/test_phase6_hybrid.py tests/test_security_and_stress.py -m "unit or security"
```

### Running J.A.R.V.I.S.
- **Windows Desktop Assistant (HUD + Voice):** `python main.py`
  - **Live HUD AI Provider Selector:** Switch directly between **LOCAL** (Ollama), **ONLINE** (OpenRouter), and **AUTO** (`HybridRouter`) from the top HUD bar without restarting. The live status badge displays `LOCAL`, `ONLINE`, `AUTO`, `OFFLINE`, or `ERROR` along with the **actual** model and provider used for each response.
  - **Spotify Web API (Optional):** Set `JARVIS_SPOTIFY_CLIENT_ID` in `.env` and say *"connect Spotify"* for OAuth 2.0 PKCE playback control (Spotify Premium + an active device required; falls back to desktop search URI when unauthenticated).
  - **Screen Vision (Optional):** Run `ollama pull llava:latest` for multimodal visual analysis (`analyze_screen`); screenshot capture (`capture_screenshot`) works out of the box with consent guards.
- **Cloud API & Mobile Web UI:** `uvicorn cloud.app:app --host 127.0.0.1 --port 8000` (open `http://127.0.0.1:8000` in your browser)
- **Docker (Cloud Backend):** `cp .env.cloud.example .env.cloud && docker compose up --build`

---

## Documentation Index
- **[Installation Guide](docs/INSTALLATION.md)** — Windows, Linux, macOS, Ollama & OpenRouter setup
- **[Configuration Reference](docs/CONFIGURATION.md)** — Environment variables & `mcp_servers.json`
- **[Hybrid AI Architecture](docs/HYBRID_AI.md)** — Routing modes, privacy controls, and cost limits
- **[Cloud & Mobile API Reference](docs/API_REFERENCE.md)** — REST endpoints, WebSockets, and device bridge
- **[Cloud Deployment Guide](CLOUD_DEPLOYMENT_GUIDE.md)** — Fly.io / Railway / Render comparison & Docker setup
- **[Security Architecture](SECURITY_ARCHITECTURE.md)** & **[SECURITY.md](SECURITY.md)** — Threat model & controls
- **[Testing & Quality Gates](TESTING.md)** — Running `unit`, `integration`, `security`, and `stress` suites
- **[Troubleshooting](docs/TROUBLESHOOTING.md)** — Common setup and runtime fixes
- **[Roadmap](ROADMAP.md)** | **[Changelog](CHANGELOG.md)** | **[Contributing](CONTRIBUTING.md)** | **[Code of Conduct](CODE_OF_CONDUCT.md)**

---

## Screenshots
> *No pre-rendered screenshots are bundled in the repository yet. Launch `python main.py` for the Windows Dark-Cyan HUD or `uvicorn cloud.app:app` (`http://127.0.0.1:8000`) for the responsive Web UI.*

---

## Contributing & License
Contributions are welcome—please read [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).  
Licensed under the **MIT License** ([`LICENSE`](https://github.com/Sunando12/jarvis/blob/main/LICENSE)).
