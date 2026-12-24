"""Configuration for the local, GUI-only J.A.R.V.I.S. assistant."""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Dict


def _load_dotenv(dotenv_path: Path | None = None) -> None:
    """Load key=value pairs from local .env into os.environ without overwriting existing vars."""
    target = dotenv_path or (Path(__file__).resolve().parent / ".env")
    if not target.exists() or not target.is_file():
        return
    try:
        for raw_line in target.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)
    except OSError:
        pass


_load_dotenv()


@dataclass(frozen=True)
class Settings:
    # Verified Windows Ollama endpoint.  The client retains the hostname form
    # as a fallback for installations that bind it differently.
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_fallback_url: str = "http://localhost:11434"
    # Canonical Ollama tags first, then the aliases already commonly installed
    # by the Windows Ollama application.
    preferred_models: tuple[str, ...] = (
        "qwen2.5-coder:7b",
        "qwen3:30b", "qwen3-coder:30b", "qwen3:latest", "qwen3-coder-32k:latest"
    )
    request_timeout_s: float = 180.0
    push_to_talk_hotkey: str = "ctrl+alt+j"
    emergency_abort_hotkey: str = "esc"
    mute_hotkey: str = "ctrl+alt+m"
    briefing_hotkey: str = "ctrl+alt+b"
    focus_hotkey: str = "ctrl+alt+f"
    user_title: str = "Sir"
    tts_rate: int = 185
    wake_word: str = "jarvis"
    continuous_voice_enabled: bool = True
    microphone_index: int | None = None  # None selects the Windows default input device.
    microphone_name: str | None = None  # Substring match for preferred microphone device name
    speech_pause_threshold_s: float = 1.4  # Trailing silence required to endpoint utterance
    speech_pre_roll_ms: int = 400  # Pre-roll ring buffer (ms) to capture initial syllables
    speech_max_utterance_s: float = 15.0  # Max recording duration cap
    speech_energy_threshold: float = 0.012  # Base RMS energy threshold for VAD
    max_agent_rounds: int = 100
    memory_database: Path = Path(__file__).resolve().parent / "data" / "jarvis_memory.sqlite3"
    application_aliases: Dict[str, str] = field(default_factory=lambda: {
        # Prefer .lnk shortcuts or full executable paths that you trust.
        "notepad": "notepad.exe",
        "calculator": "calc.exe",
        "settings": "ms-settings:",
        "chrome": "chrome.exe",
        "microsoft edge": "msedge.exe",
        "spotify": "spotify:",
        "vscode": "code",
        "visual studio code": "code",
        "file explorer": "explorer.exe",
        "explorer": "explorer.exe",
        "paint": "mspaint.exe",
        "cmd": "cmd.exe",
        "command prompt": "cmd.exe",
        "terminal": "cmd.exe",
        "clock": "ms-clock:",
        "alarms": "ms-clock:",
        "task manager": "taskmgr.exe",
        "taskmgr": "taskmgr.exe",
    })
    website_aliases: Dict[str, str] = field(default_factory=lambda: {
        "google": "https://www.google.com",
        "youtube": "https://www.youtube.com",
        "github": "https://github.com",
        "calendar": "https://calendar.google.com",
    })

    # ── UI / Theme ──────────────────────────────────────────────────────
    # "modern" = new futuristic dashboard; "classic" = original compact HUD.
    hud_theme: str = field(default_factory=lambda: os.environ.get("JARVIS_HUD_THEME", "modern"))

    # ── Two-Tier Model Routing ──────────────────────────────────────────
    # Fast model: qwen2.5-coder:7b runs 100% in GPU VRAM for instant daily commands (~1-2s).
    fast_model: str = field(default_factory=lambda: os.environ.get("JARVIS_FAST_MODEL", "qwen2.5-coder:7b"))
    # Heavy model: 27B model (qwen3.8-27b-64k:latest) for coding & deep reasoning.
    heavy_model: str = field(default_factory=lambda: os.environ.get("JARVIS_HEAVY_MODEL", "qwen3.8-27b-64k:latest"))

    # ── Casual Voice & Neural TTS ───────────────────────────────────────
    # Local Kokoro ONNX model and voices paths (optional, falls back to Windows SAPI)
    kokoro_model_path: Path | None = None
    kokoro_voices_path: Path | None = None
    follow_up_timeout_s: float = 8.0
    streaming_tts_enabled: bool = True

    # ── Context Mode ────────────────────────────────────────────────────
    active_mode: str = field(default_factory=lambda: os.environ.get("JARVIS_ACTIVE_MODE", "default"))

    # ── Sandbox Mode ────────────────────────────────────────────────────
    # True = full safety guardrails, allowlists, and confirmation prompts
    # False = unrestricted action execution with resilient error handling
    sandbox_mode: bool = field(
        default_factory=lambda: os.environ.get("JARVIS_SANDBOX_MODE", "1").strip().lower() not in {"0", "false", "no", "off"}
    )

    # ── Startup Salute ──────────────────────────────────────────────────
    startup_salute_enabled: bool = field(
        default_factory=lambda: os.environ.get("JARVIS_STARTUP_SALUTE", "1").strip().lower() not in {"0", "false", "no", "off"}
    )

    # ── Voice Lock & Speaker Verification ──────────────────────────────
    voice_lock_enabled: bool = field(
        default_factory=lambda: os.environ.get("JARVIS_VOICE_LOCK", "0").strip().lower() in {"1", "true", "yes", "on"}
    )
    voice_lock_threshold: float = 0.72
    voice_profiles_dir: Path = field(default_factory=lambda: Path(__file__).resolve().parent / "voice" / "profiles")

    # ── Advanced Extensions (Vision, MCP, Hardware Lab) ────────────────
    vision_model: str = field(default_factory=lambda: os.environ.get("JARVIS_VISION_MODEL", "llava:latest"))
    mcp_config_file: Path = field(default_factory=lambda: Path(__file__).resolve().parent / "data" / "mcp_servers.json")
    hardware_lab_default_baud: int = 115200

    # ── UI / Animation / Accessibility ──────────────────────────────────
    # If True, disables high-frequency canvas spin and heavy particle oscillations
    reduced_motion: bool = field(
        default_factory=lambda: os.environ.get("JARVIS_REDUCED_MOTION", "0").strip().lower() in {"1", "true", "yes", "on"}
    )
    boot_timeout_s: float = 3.0

    # ── Logging & Telemetry ─────────────────────────────────────────────
    log_file: Path = field(default_factory=lambda: Path(__file__).resolve().parent / "logs" / "jarvis.log")
    telemetry_file: Path = field(default_factory=lambda: Path(__file__).resolve().parent / "logs" / "telemetry.jsonl")

    # ── Hybrid AI / OpenRouter Cloud Configuration ──────────────────────
    openai_base_url: str = field(default_factory=lambda: os.environ.get("JARVIS_OPENAI_BASE_URL", "").strip())
    cloud_model: str = field(default_factory=lambda: os.environ.get("JARVIS_CLOUD_MODEL", "auto_free").strip())
    hybrid_mode: str = field(default_factory=lambda: os.environ.get("JARVIS_HYBRID_MODE", "local_first").strip())
    max_session_cost_usd: float = field(
        default_factory=lambda: float(os.environ.get("JARVIS_MAX_SESSION_COST_USD", "0.50"))
    )


SETTINGS = Settings()
