# J.A.R.V.I.S. 2.0 — Beginner-Friendly Installation Guide

This guide walks through setting up J.A.R.V.I.S. 2.0 from scratch on **Windows 10/11** (full desktop HUD + voice + automation + cloud), **Linux**, and **macOS** (cloud backend, core runtime, memory, and tests).

---

## 1. Hardware & Software Requirements

### Minimum Requirements (Cloud / Core / CLI Mode)
- **OS:** Windows 10/11, Ubuntu/Debian Linux, or macOS 12+
- **Python:** Python **3.11** (3.11+ supported)
- **RAM:** 4 GB (if using OpenRouter cloud models only) or 8 GB (for small local 7B quantized Ollama models)
- **Disk:** 2 GB free (plus 5–20 GB if downloading local Ollama models)

### Recommended Requirements (Local AI + Voice + Desktop HUD)
- **OS:** Windows 10/11 (required for `pywinauto`, `pywin32`, Windows SAPI TTS, and `GUIController`)
- **RAM:** 16–24 GB
- **GPU:** NVIDIA GPU with 8 GB+ VRAM (for running `qwen2.5-coder:7b` locally in VRAM via Ollama)

---

## 2. Step-by-Step Installation

### Step 1: Install Git and Python 3.11
- **Windows:** Install Python 3.11 from [python.org](https://www.python.org/downloads/) (check **"Add Python to PATH"**) and Git from [git-scm.com](https://git-scm.com/).
- **Linux (Ubuntu/Debian):** `sudo apt update && sudo apt install -y python3.11 python3.11-venv python3-pip git`
- **macOS:** `brew install python@3.11 git`

### Step 2: Clone the Repository
```bash
git clone https://github.com/Sunando12/jarvis.git
cd jarvis
```
*What this does:* Downloads the J.A.R.V.I.S. 2.0 source code into a `jarvis` folder and enters it.

### Step 3: Create and Activate a Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```
*(If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.)*

**Linux / macOS:**
```bash
python3.11 -m venv .venv
source .venv/bin/activate
```
*What this does:* Creates an isolated Python environment so J.A.R.V.I.S. packages do not conflict with your system Python.

### Step 4: Install Dependencies

- **Option A — Cloud / Portable Backend (Windows, Linux, macOS):**
  ```bash
  python -m pip install --upgrade pip
  pip install -r requirements-cloud.txt
  ```
- **Option B — Full Windows Desktop Assistant (HUD + Voice + GUI + Hardware + Cloud):**
  ```powershell
  python -m pip install --upgrade pip
  pip install -r requirements.txt
  pip install -r requirements-cloud.txt
  ```
  Optional Playwright web research browser:
  ```powershell
  pip install playwright
  python -m playwright install chromium
  ```

> **Required vs. Optional:** `pydantic`, `numpy`, `fastapi`, `uvicorn`, `websockets`, `httpx`, and `pytest` are required for core + cloud + tests. `pyautogui`, `pywinauto`, `pywin32`, `sounddevice`, `faster-whisper`, `pyserial`, `nvidia-ml-py`, and `playwright` are optional desktop/hardware extensions.

### Step 5: Configure Environment Variables
Copy `.env.example` to `.env` (never commit `.env`!):

**Windows PowerShell:**
```powershell
Copy-Item .env.example .env
```
**Linux / macOS:**
```bash
cp .env.example .env
```
Edit `.env` to set your preferred local models or OpenRouter API key (`JARVIS_OPENAI_API_KEY`).

### Step 6: Install Ollama (Local AI)
1. Download Ollama from [ollama.com](https://ollama.com/) and start it (`ollama serve`).
2. Pull the recommended fast local model (~4.7 GB):
   ```bash
   ollama pull qwen2.5-coder:7b
   ```

### Step 7: Configure OpenRouter (Optional Cloud AI)
1. Create an API key at [openrouter.ai](https://openrouter.ai/).
2. In `.env`, set:
   ```ini
   JARVIS_OPENAI_BASE_URL=https://openrouter.ai/api/v1
   JARVIS_OPENAI_API_KEY=your_openrouter_key_here
   JARVIS_CLOUD_MODEL=liquid/lfm-3-1.7b:free
   JARVIS_HYBRID_MODE=local_first
   ```

### Step 8: Run Diagnostics, Start J.A.R.V.I.S., and Run Tests
```bash
# Check system readiness
python main.py --doctor

# Start Windows Desktop HUD (Windows only)
python main.py

# Or start the Cloud / Web UI server (Windows, Linux, macOS)
uvicorn cloud.app:app --host 127.0.0.1 --port 8000
```
Run the portable test suite to verify your installation:
```bash
pytest tests/test_runtime_and_security.py tests/test_memory_and_models.py tests/test_openrouter_integration.py tests/test_phase6_hybrid.py tests/test_security_and_stress.py -m "unit or security"
pytest tests/test_phase7_cloud.py
```
