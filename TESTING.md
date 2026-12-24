# J.A.R.V.I.S. 2.0 — Testing & Quality Gates

## 1. Pytest Markers & Test Organization
All new and refactored tests are organized with explicit markers in `pytest.ini`:
- `unit`: Fast, isolated unit tests (`pytest -m unit`)
- `integration`: Multi-component, SQLite WAL, or real subprocess integration tests (`pytest -m integration`)
- `security`: Security policy, SSRF, path restriction, schema rejection, and confirmation gate tests (`pytest -m security`)
- `stress`: Concurrency, 1,000-record scale, timeout/fallback, and reliability tests (`pytest -m stress`)

### Separate Execution Commands
```bash
# Run full suite in a single process
pytest

# Run by category
pytest -m unit
pytest -m integration
pytest -m security
pytest -m stress
```

## 2. Real vs. Mocked Integrations
- **Real Integrations Tested:** SQLite WAL `CheckpointStore` & `LocalMemory` (1,000-record scale, FTS5, embeddings, TTL), `AgentRuntime` multi-threaded scheduling/cancellation, `SandboxedSubprocessRunner` (`shell=False`), real STDIO `MCPServerConnection` subprocesses, `SecurityAuditLog` JSONL rotation, Windows UIA `ScreenAnalyzer.extract_ui_context()`, `HybridRouter` privacy/cost/mode routing logic, and `HardwareLab` firmware analysis/workspace scaffolding.
- **Mocked / Stubbed in Unit Tests:** Cloud OpenAI-compatible HTTP endpoints (`_MockProviderAdapter` in `test_phase6_hybrid.py`), physical microcontroller serial ports/flashing (`pyserial`, `esptool.py`), live Ollama HTTP calls in `test_cancellation.py` / `test_vision.py`, and live Chromium scraping in `test_agents_and_research.py`.
- **Environment Diagnostics:** Run `python main.py --doctor` to verify local Python packages, audio devices, Ollama connectivity, and Playwright Chromium availability.
