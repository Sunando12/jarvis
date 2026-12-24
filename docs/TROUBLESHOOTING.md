# J.A.R.V.I.S. 2.0 — Troubleshooting

## 1. `Ollama is unavailable` / Connection Refused
- Start Ollama (`ollama serve` or launch the Ollama desktop app).
- Verify it responds at `http://127.0.0.1:11434/api/tags` and pull a model: `ollama pull qwen2.5-coder:7b`.

## 2. `Cloud provider authentication failed (HTTP 401)`
- Verify `JARVIS_OPENAI_API_KEY` is set in `.env` (no quotes/spaces) and `JARVIS_OPENAI_BASE_URL=https://openrouter.ai/api/v1`.
- Ensure your OpenRouter key has not been revoked.

## 3. `HTTP 429` or Timeout on `:free` Models
- Upstream free queues can be busy. `HybridRouter` automatically falls back to local Ollama when `local_available=True`.

## 4. `PyAudio` / Microphone Install Fails on Windows
- `PyAudio` is optional for text/cloud mode. On Windows, install via `pip install PyAudio` or use `pip install -r requirements-cloud.txt` for headless/cloud usage.

## 5. `tests/test_hud.py` Skipped on Windows
- On some Windows Python installations, creating multiple `tk.Tk()` roots in one process triggers `tk.TclError`. Run `pytest tests/test_hud.py` standalone to verify the HUD directly.
