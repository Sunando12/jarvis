# J.A.R.V.I.S. 2.0 — Configuration Reference

All runtime configuration is loaded from environment variables and the local git-ignored `.env` file (`config.py:_load_dotenv()`). Explicit OS environment variables always take precedence over `.env`.

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `JARVIS_OLLAMA_URL` | `http://127.0.0.1:11434` | Primary local Ollama endpoint |
| `JARVIS_FAST_MODEL` | `qwen2.5-coder:7b` | Fast local model for low-latency chat/actions |
| `JARVIS_HEAVY_MODEL` | `qwen3.8-27b-64k:latest` | Heavy local model for coding/deep reasoning |
| `JARVIS_OPENAI_BASE_URL` | `""` | OpenAI-compatible / OpenRouter URL (`https://openrouter.ai/api/v1`) |
| `JARVIS_OPENAI_API_KEY` | `""` | Cloud provider API key (keep in `.env` only; never commit) |
| `JARVIS_CLOUD_MODEL` | `auto_free` | Cloud model ID (e.g., `liquid/lfm-3-1.7b:free`) |
| `JARVIS_HYBRID_MODE` | `local_first` | `local_first`, `cloud_first`, `automatic_hybrid`, `offline_only`, `manual` |
| `JARVIS_MAX_SESSION_COST_USD` | `0.50` | Maximum cloud spend per session before falling back to local |
| `JARVIS_SANDBOX_MODE` | `1` | `1` = least-privilege guardrails & confirmation prompts active |
| `JARVIS_HUD_THEME` | `modern` | `modern` (dark cyan dashboard) or `classic` |
| `JARVIS_CLOUD_DB` | `data/cloud_jarvis.sqlite3` | SQLite path for FastAPI cloud backend |
| `JARVIS_CORS_ORIGINS` | `http://localhost:8000,http://127.0.0.1:8000` | Comma-separated allowed browser origins |
| `JARVIS_AUTH_RATE_LIMIT` | `20` | Auth requests per 60 seconds |
| `JARVIS_API_RATE_LIMIT` | `60` | Authenticated API requests per 60 seconds |
| `JARVIS_OTLP_ENDPOINT` | `""` | Optional OpenTelemetry OTLP collector endpoint |

## MCP Server Configuration (`data/mcp_servers.json`)
```json
{
  "mcpServers": {
    "example_server": {
      "command": "python",
      "args": ["path/to/server.py"],
      "trusted": false,
      "timeout_s": 10.0,
      "blocked_tools": ["dangerous_tool"]
    }
  }
}
```
Untrusted servers (`"trusted": false`) register tools as high-impact (requiring user confirmation in Sandbox mode) and cannot shadow built-in tools.
