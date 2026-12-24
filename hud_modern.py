"""Futuristic J.A.R.V.I.S. command-center HUD — Tkinter Canvas dashboard.

Code-generated dark cyan telemetry aesthetic matching the reference HUD:
- Top status strip with clock, model pill, state badge, safety badge, and mic status
- Left SYSTEM TELEMETRY card with tabular monospace alignment
- Right MISSION STATUS card with task/window wrapping and styled recent actions
- Center J.A.R.V.I.S. arc reactor reticle with radial ticks, orbital arcs, and pulse
- Bottom dual-symmetrical audio waveform, command input bar, and collapsible log panel

Communicates with background threads exclusively through self.events queue
and Tk's after() loop — no direct widget mutation from worker threads.
"""
from __future__ import annotations

import math
import os
import queue
import sys
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Callable, List, Optional

# Ensure Windows Tkinter deterministically locates standard tcl/tk runtime files
_tcl_dir = os.path.join(sys.prefix, "tcl", "tcl8.6")
_tk_dir = os.path.join(sys.prefix, "tcl", "tk8.6")
if os.path.exists(_tcl_dir) and "TCL_LIBRARY" not in os.environ:
    os.environ["TCL_LIBRARY"] = _tcl_dir
if os.path.exists(_tk_dir) and "TK_LIBRARY" not in os.environ:
    os.environ["TK_LIBRARY"] = _tk_dir

# ── Color palette (dark cyan telemetry theme) ───────────────────────────
_C = {
    "bg":          "#040914",      # deep space navy/black background
    "panel":       "#081526",      # refined glass card surface
    "panel_inner": "#061222",      # sunken card background
    "panel_edge":  "#0e3d5c",      # tech cyan border
    "edge_glow":   "#00e5ff",      # hairline cyan highlight
    "cyan":        "#00e5ff",      # electric cyan
    "cyan_dim":    "#0a7e96",      # deep cyan for subtle text/ticks
    "cyan_glow":   "#38ffff",      # intense neon cyan for speaking/active
    "cyan_faint":  "#062b3a",      # faint grid / background rings
    "amber":       "#ffb300",      # amber alert/acting
    "amber_dim":   "#7a5500",      # subdued amber
    "red":         "#ff4444",      # microphone off / error
    "green":       "#00e676",      # verified / safe / microphone active
    "text":        "#dff6fc",      # primary readable cyan-white text
    "text_dim":    "#6e93a8",      # secondary descriptive label text
    "white":       "#ffffff",
    "ring_idle":   "#0b445e",      # standby reticle rings
    "ring_active": "#00e5ff",      # active listening ring
    "ring_think":  "#00b0ff",      # analysing blue ring
    "ring_act":    "#ffa726",      # executing amber ring
    "confirm_bg":  "#1a0a00",
    "confirm_edge":"#ff6600",
}

# State -> (core colour, ring colour, display label)
_STATE_VISUAL = {
    "IDLE":       (_C["cyan_dim"],   _C["ring_idle"],   "STANDBY"),
    "LISTENING":  (_C["cyan"],       _C["ring_active"], "LISTENING"),
    "THINKING":   (_C["ring_think"], _C["ring_think"],  "ANALYSING"),
    "ACTING":     (_C["ring_act"],   _C["ring_act"],    "EXECUTING"),
    "SPEAKING":   (_C["cyan_glow"],  _C["cyan"],        "SPEAKING"),
    "CONFIRMATION REQUIRED": (_C["amber"], _C["confirm_edge"], "CONFIRM"),
    "BOOTING":    (_C["cyan"],       _C["ring_idle"],   "INITIALIZING"),
}


class JarvisHUD:
    """Full-dashboard HUD with dark cyan telemetry presentation and 100% backward compatibility."""

    # ── geometry constants ──────────────────────────────────────────────
    _WIN_W, _WIN_H = 1140, 760           # default dimensions; scales on resize
    _CORE_R = 76                         # arc-core outer radius
    _RING_GAP = 9
    _TICK_MS = 16                        # 60 fps smooth delta-time animation
    _WAVE_PTS = 128
    _LOG_MAX = 200                       # lines kept in log buffer

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("J.A.R.V.I.S. // COMMAND CENTER")
        self.root.configure(bg=_C["bg"])
        self.root.geometry(f"{self._WIN_W}x{self._WIN_H}")
        self.root.minsize(880, 580)

        # ── accessibility & animation tuning ────────────────────────────
        try:
            from config import SETTINGS
            self.reduced_motion = getattr(SETTINGS, "reduced_motion", False)
        except Exception:
            self.reduced_motion = False

        self._TICK_MS = 66 if self.reduced_motion else 16
        self._last_tick_time = time.monotonic()
        self._dt = 0.016
        self._mic_level_smoothed = 0.0
        self._wave_energy = 0.25
        self._spin_momentum = 0.8
        self._on_stop_triggered = False

        # ── boot sequence state ─────────────────────────────────────────
        self._boot_active = False
        self._boot_complete = False
        self._boot_transition = 0.0
        self._boot_stages: dict[str, dict] = {}

        # ── fonts ───────────────────────────────────────────────────────
        self._fn_header = tkfont.Font(family="Consolas",  size=12, weight="bold")
        self._fn_title  = tkfont.Font(family="Segoe UI",  size=11, weight="bold")
        self._fn_label  = tkfont.Font(family="Consolas",  size=9)
        self._fn_value  = tkfont.Font(family="Consolas",  size=10, weight="bold")
        self._fn_big    = tkfont.Font(family="Segoe UI",  size=20, weight="bold")
        self._fn_small  = tkfont.Font(family="Consolas",  size=8)
        self._fn_input  = tkfont.Font(family="Consolas",  size=11)

        # ── state variables (thread-safe via events queue only) ─────────
        self.status      = tk.StringVar(value="IDLE")
        self.context     = tk.StringVar(value="Active window: scanning…")
        self.privacy     = tk.StringVar(value="MICROPHONE: OFF")
        self._model_name = tk.StringVar(value="—")
        self._safety     = tk.StringVar(value="SAFE")
        self._task       = tk.StringVar(value="No active task")
        self._verify     = tk.StringVar(value="—")
        self.sandbox_enabled = tk.BooleanVar(value=True)

        self.events: queue.Queue[tuple[str, str]] = queue.Queue()
        self._phase      = 0.0
        self._ring_angle = 0.0
        self._wave_data: list[float] = [0.0] * self._WAVE_PTS
        self._on_text: Callable[[str], None] | None = None
        self._on_voice_toggle: Callable[[], None] | None = None
        self._on_sandbox_toggle: Callable[[], None] | None = None
        self._on_stop: Callable[[], None] | None = None
        self._on_model_switch: Callable[[str, Optional[str]], None] | None = None
        self._ai_mode_var = tk.StringVar(value="AUTO")
        self._ai_status_var = tk.StringVar(value="AUTO")
        self._ai_model_var = tk.StringVar(value="Auto (HybridRouter)")
        self._ai_active_var = tk.StringVar(value="Active: detecting…")
        self._local_models_cache: List[str] = []
        self._cloud_models_cache: List[str] = []
        self._log_lines: list[str] = []
        self._actions: list[tuple[str, str, str]] = []  # (time, stage, detail)
        self._log_panel_visible = False
        self._confirm_overlay: Optional[int] = None
        self._tick_timer_id: Optional[str] = None
        self._mic_level: float = 0.0

        self._build_layout()
        self._schedule_tick()

    # ────────────────────────────────────────────────────────────────────
    # Layout construction
    # ────────────────────────────────────────────────────────────────────
    def _build_layout(self) -> None:
        # ── Top status strip (with dark glass border & cyan accent) ────
        self._bar = tk.Frame(self.root, bg=_C["panel_inner"], height=38,
                             highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._bar.pack(fill="x", side="top", padx=6, pady=(6, 2))
        self._bar.pack_propagate(False)

        # Left: Clock pill + Divider + Model badge
        self._clock_pill = tk.Frame(self._bar, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._clock_pill.pack(side="left", padx=(8, 4), pady=4)
        self._lbl_time = tk.Label(self._clock_pill, text="00:00:00", fg=_C["cyan"],
                                  bg=_C["panel"], font=self._fn_value, padx=6)
        self._lbl_time.pack()

        tk.Label(self._bar, text="//", fg=_C["cyan_dim"], bg=_C["panel_inner"],
                 font=self._fn_label).pack(side="left", padx=2)

        self._model_pill = tk.Frame(self._bar, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._model_pill.pack(side="left", padx=4, pady=4)
        self._lbl_model = tk.Label(self._model_pill, textvariable=self._model_name,
                                   fg=_C["text"], bg=_C["panel"], font=self._fn_label, padx=8)
        self._lbl_model.pack()

        self._mode_var = tk.StringVar(value="MODE: DEFAULT")
        self._mode_pill = tk.Frame(self._bar, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._mode_pill.pack(side="left", padx=4, pady=4)
        self._lbl_mode = tk.Label(self._mode_pill, textvariable=self._mode_var,
                                  fg=_C["cyan_dim"], bg=_C["panel"], font=self._fn_small, padx=6)
        self._lbl_mode.pack()

        # Right: Mic status + Safety badge + Dynamic State indicator
        self._mic_pill = tk.Frame(self._bar, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._mic_pill.pack(side="right", padx=(4, 8), pady=4)
        self._lbl_privacy = tk.Label(self._mic_pill, textvariable=self.privacy,
                                     fg=_C["red"], bg=_C["panel"], font=self._fn_label, padx=8)
        self._lbl_privacy.pack()

        self._safety_pill = tk.Frame(self._bar, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._safety_pill.pack(side="right", padx=4, pady=4)
        self._lbl_safety = tk.Label(self._safety_pill, textvariable=self._safety,
                                    fg=_C["green"], bg=_C["panel"], font=self._fn_value, padx=8)
        self._lbl_safety.pack()

        self._sandbox_pill = tk.Frame(self._bar, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._sandbox_pill.pack(side="right", padx=4, pady=4)
        self._lbl_sandbox = tk.Label(self._sandbox_pill, text="🛡️ SANDBOX: ON",
                                     fg=_C["cyan"], bg=_C["panel"], font=self._fn_value, padx=8, cursor="hand2")
        self._lbl_sandbox.pack()
        self._lbl_sandbox.bind("<Button-1>", lambda _e: self._trigger_sandbox_toggle())

        self._status_pill = tk.Frame(self._bar, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._status_pill.pack(side="right", padx=4, pady=4)
        self._lbl_status = tk.Label(self._status_pill, textvariable=self.status,
                                    fg=_C["amber"], bg=_C["panel"], font=self._fn_value, padx=8)
        self._lbl_status.pack()

        # ── Visible AI Provider & Model Selector Strip ───────────────────
        self._ai_bar = tk.Frame(self.root, bg=_C["panel_inner"], height=34,
                                highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._ai_bar.pack(fill="x", side="top", padx=6, pady=(0, 2))
        self._ai_bar.pack_propagate(False)

        tk.Label(self._ai_bar, text="AI PROVIDER:", fg=_C["cyan_dim"], bg=_C["panel_inner"],
                 font=self._fn_small, padx=8).pack(side="left")

        self._btn_ai_local = tk.Button(
            self._ai_bar, text="LOCAL", command=lambda: self._select_ai_mode("LOCAL"),
            bg=_C["panel"], fg=_C["text_dim"], relief="flat", font=self._fn_small,
            padx=8, pady=2, cursor="hand2", highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._btn_ai_local.pack(side="left", padx=2, pady=4)

        self._btn_ai_online = tk.Button(
            self._ai_bar, text="ONLINE", command=lambda: self._select_ai_mode("ONLINE"),
            bg=_C["panel"], fg=_C["text_dim"], relief="flat", font=self._fn_small,
            padx=8, pady=2, cursor="hand2", highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._btn_ai_online.pack(side="left", padx=2, pady=4)

        self._btn_ai_auto = tk.Button(
            self._ai_bar, text="AUTO", command=lambda: self._select_ai_mode("AUTO"),
            bg="#0e3a4c", fg=_C["cyan_glow"], relief="flat", font=self._fn_small,
            padx=8, pady=2, cursor="hand2", highlightbackground=_C["cyan"], highlightthickness=1)
        self._btn_ai_auto.pack(side="left", padx=(2, 8), pady=4)

        try:
            style = ttk.Style()
            style.configure("Jarvis.TCombobox", fieldbackground=_C["panel"], background=_C["panel"], foreground=_C["cyan"])
        except Exception:
            pass
        self._model_combo = ttk.Combobox(
            self._ai_bar, textvariable=self._ai_model_var, state="readonly",
            width=28, font=self._fn_small, style="Jarvis.TCombobox",
        )
        self._model_combo["values"] = ["Auto (HybridRouter)"]
        self._model_combo.pack(side="left", padx=4, pady=5)
        self._model_combo.bind("<<ComboboxSelected>>", self._on_combo_model_selected)

        self._ai_status_pill = tk.Frame(self._ai_bar, bg=_C["panel"], highlightbackground=_C["cyan_dim"], highlightthickness=1)
        self._ai_status_pill.pack(side="left", padx=6, pady=4)
        self._lbl_ai_status = tk.Label(self._ai_status_pill, textvariable=self._ai_status_var,
                                       fg=_C["cyan"], bg=_C["panel"], font=self._fn_value, padx=8)
        self._lbl_ai_status.pack()

        self._lbl_ai_active = tk.Label(self._ai_bar, textvariable=self._ai_active_var,
                                       fg=_C["text_dim"], bg=_C["panel_inner"], font=self._fn_small, padx=6)
        self._lbl_ai_active.pack(side="left", fill="x", expand=True)

        self._btn_ai_privacy = tk.Button(
            self._ai_bar, text="⚙ PRIVACY", command=self.open_privacy_settings,
            bg=_C["panel"], fg=_C["cyan_dim"], relief="flat", font=self._fn_small,
            padx=8, pady=2, cursor="hand2", highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._btn_ai_privacy.pack(side="right", padx=(4, 8), pady=4)

        # ── Main area: Left panel | Central Core | Right panel ──────────
        self._body = tk.Frame(self.root, bg=_C["bg"])
        self._body.pack(fill="both", expand=True, padx=6, pady=4)

        # ── Left panel — SYSTEM TELEMETRY ───────────────────────────────
        self._left = tk.Frame(self._body, bg=_C["panel"], width=265,
                              highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._left.pack(side="left", fill="y", padx=(0, 4))
        self._left.pack_propagate(False)

        self._build_panel_title(self._left, "SYSTEM TELEMETRY")
        self._telem_labels: dict[str, tk.Label] = {}

        # ── Telemetry Section 1: Dynamic Hardware Metrics ──────────────
        self._add_section_header(self._left, "HARDWARE SENSORS")
        self._telem_labels["CPU"] = self._add_kv_row(self._left, "CPU", "i7-13620H …")
        self._telem_labels["RAM"] = self._add_kv_row(self._left, "RAM", "…/24.0GB DDR5")
        self._telem_labels["GPU"] = self._add_kv_row(self._left, "GPU", "RTX 5050 …")
        self._telem_labels["PWR"] = self._add_kv_row(self._left, "PWR", "— | 100% [AC]")

        # ── Telemetry Section 2: Agent Runtime & Safety ────────────────
        self._add_section_header(self._left, "RUNTIME & SAFETY")
        for key, default in [("SANDBOX", "ON (GUARDED)"),
                             ("MODEL", "—"),
                             ("OLLAMA", "ONLINE (127.0.0.1)"),
                             ("VOICE", "OFF"),
                             ("MIC", "OFF"),
                             ("UPTIME", "0h 00m 00s"), ("EVENTS", "0")]:
            self._telem_labels[key] = self._add_kv_row(self._left, key, default)

        # ── Telemetry Section 3: Per-Model Health & VRAM ───────────────
        self._add_section_header(self._left, "MODELS HEALTH")
        self._telem_labels["FAST_MODEL"] = self._add_kv_row(self._left, "FAST", "qwen2.5-7b …")
        self._telem_labels["HEAVY_MODEL"] = self._add_kv_row(self._left, "HEAVY", "qwen3.8-27b …")
        self._telem_labels["BACKUP_MODEL"] = self._add_kv_row(self._left, "BACKUP", "qwen3-coder …")

        # Telemetry footer decor
        self._left_footer = tk.Label(self._left, text="└────────────────────────┘",
                                     fg=_C["cyan_dim"], bg=_C["panel"], font=self._fn_small, anchor="s")
        self._left_footer.pack(side="bottom", pady=4)

        # ── Center — Arc core canvas ────────────────────────────────────
        self._center = tk.Frame(self._body, bg=_C["bg"])
        self._center.pack(side="left", fill="both", expand=True, padx=4)

        self._core_canvas = tk.Canvas(self._center, bg=_C["bg"], highlightthickness=0)
        self._core_canvas.pack(fill="both", expand=True)

        # ── Right panel — MISSION STATUS ────────────────────────────────
        self._right = tk.Frame(self._body, bg=_C["panel"], width=250,
                               highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._right.pack(side="right", fill="y", padx=(4, 0))
        self._right.pack_propagate(False)

        self._build_panel_title(self._right, "MISSION STATUS")
        self._task_labels: dict[str, tk.Label] = {}
        for key, var in [("TASK", self._task), ("VERIFY", self._verify),
                         ("WINDOW", self.context)]:
            lbl = tk.Label(self._right, text=f"▸ {key}", fg=_C["cyan_dim"], bg=_C["panel"],
                           font=self._fn_small, anchor="w")
            lbl.pack(fill="x", padx=10, pady=(6, 0))
            val = tk.Label(self._right, textvariable=var, fg=_C["text"], bg=_C["panel"],
                           font=self._fn_label, anchor="w", wraplength=220, justify="left")
            val.pack(fill="x", padx=10)
            self._task_labels[key] = val

        # Recent actions list
        tk.Label(self._right, text="▸ RECENT ACTIONS", fg=_C["cyan_dim"], bg=_C["panel"],
                 font=self._fn_small, anchor="w").pack(fill="x", padx=10, pady=(12, 2))
        self._actions_text = tk.Text(self._right, bg=_C["panel_inner"], fg=_C["cyan_dim"],
                                     font=self._fn_small, height=10,
                                     relief="flat", state="disabled", wrap="word",
                                     borderwidth=0, highlightthickness=1,
                                     highlightbackground=_C["panel_edge"])
        self._actions_text.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        # ── Bottom area: Waveform + Input row ───────────────────────────
        self._bottom = tk.Frame(self.root, bg=_C["bg"])
        self._bottom.pack(fill="x", side="bottom", padx=6, pady=(0, 6))

        # Waveform canvas with subtle border frame
        self._wave_frame = tk.Frame(self._bottom, bg=_C["panel_inner"],
                                    highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._wave_frame.pack(fill="x", pady=(0, 4))
        self._wave_canvas = tk.Canvas(self._wave_frame, bg=_C["panel_inner"], height=46,
                                      highlightthickness=0)
        self._wave_canvas.pack(fill="x")

        # Input row
        self._input_row = tk.Frame(self._bottom, bg=_C["bg"])
        self._input_row.pack(fill="x")

        self.voice_button = tk.Button(
            self._input_row, text="🎤 VOICE: OFF", command=self._toggle_voice,
            bg=_C["panel"], fg=_C["cyan"], activebackground=_C["panel_edge"],
            activeforeground=_C["cyan_glow"], relief="flat", font=self._fn_label,
            padx=12, pady=3, cursor="hand2", highlightbackground=_C["panel_edge"], highlightthickness=1)
        self.voice_button.pack(side="left", padx=(0, 6))

        self._btn_sandbox = tk.Button(
            self._input_row, text="🛡️ SANDBOX: ON", command=self._trigger_sandbox_toggle,
            bg="#0a2533", fg=_C["cyan"], activebackground=_C["panel_edge"],
            activeforeground=_C["cyan_glow"], relief="flat", font=self._fn_label,
            padx=10, pady=3, cursor="hand2", highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._btn_sandbox.pack(side="left", padx=(0, 6))

        self.entry = tk.Entry(self._input_row, bg="#091b2c", fg=_C["white"],
                              insertbackground=_C["cyan"], font=self._fn_input,
                              relief="flat", highlightbackground=_C["panel_edge"],
                              highlightthickness=1)
        self.entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.entry.bind("<Return>", self._submit_text)

        self._btn_send = tk.Button(
            self._input_row, text="⏎", command=lambda: self._submit_text(None),
            bg=_C["panel"], fg=_C["cyan"], relief="flat", font=self._fn_value,
            padx=10, pady=3, cursor="hand2", highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._btn_send.pack(side="left", padx=(4, 0))

        self._btn_stop = tk.Button(
            self._input_row, text="⏹ STOP", command=self._trigger_stop,
            bg="#2a1215", fg="#ff4757", activebackground="#3d181c",
            activeforeground="#ff6b81", relief="flat", font=self._fn_small,
            padx=8, pady=3, cursor="hand2", highlightbackground="#5c1d24", highlightthickness=1)
        self._btn_stop.pack(side="left", padx=(4, 0))

        self._btn_help = tk.Button(
            self._input_row, text="?", command=self._show_help,
            bg=_C["panel"], fg=_C["cyan_dim"], relief="flat", font=self._fn_value,
            padx=8, pady=3, cursor="hand2", highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._btn_help.pack(side="right", padx=(4, 0))

        self._btn_log = tk.Button(
            self._input_row, text="▼ LOG", command=self._toggle_log_panel,
            bg=_C["panel"], fg=_C["text_dim"], relief="flat", font=self._fn_small,
            padx=10, pady=3, cursor="hand2", highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._btn_log.pack(side="right", padx=(4, 0))

        # Collapsible log panel (hidden by default)
        self._log_frame = tk.Frame(self.root, bg=_C["panel"],
                                   highlightbackground=_C["panel_edge"], highlightthickness=1)
        self._log_text = tk.Text(self._log_frame, bg=_C["panel"], fg=_C["text_dim"],
                                 font=self._fn_small, height=8, relief="flat",
                                 state="disabled", wrap="word", borderwidth=0,
                                 highlightthickness=0)
        self._log_text.pack(fill="both", expand=True, padx=6, pady=4)

        # Keyboard navigation & tooltips
        self.entry.bind("<Escape>", lambda _e: (self._trigger_stop(), self.root.focus_set()))
        self.root.bind("<Escape>", lambda _e: self._trigger_stop())
        self.root.bind("<Tab>", self._cycle_focus)
        self._focusables = [self.entry, self._btn_send, self._btn_stop, self._btn_sandbox, self.voice_button, self._btn_log, self._btn_help]

        self._add_tooltip(self.voice_button, "Toggle continuous wake-word listening (Ctrl+Alt+J)")
        self._add_tooltip(self._btn_sandbox, "Toggle Sandbox mode: Guardrails (ON) vs. Direct execution (OFF)")
        self._add_tooltip(self._lbl_sandbox, "Click to toggle Sandbox mode")
        self._add_tooltip(self._btn_stop, "Emergency Stop / Cancel current action, speech, or prompt (Esc)")
        self._add_tooltip(self._btn_log, "Show / hide the diagnostic telemetry log")
        self._add_tooltip(self._btn_help, "J.A.R.V.I.S. quick shortcuts: Ctrl+Alt+J (voice), Ctrl+Alt+M (mute), Esc / ⏹ STOP (abort)")
        self._add_tooltip(self._lbl_privacy, "Microphone privacy state (Active / Muted / Off)")
        self._add_tooltip(self._lbl_safety, "System safety and confirmation guard status")
        if "CPU" in self._telem_labels:
            self._add_tooltip(self._telem_labels["CPU"], "CPU utilization & clock (Intel Core i7-13620H, 10 Cores / 16 Threads)")
        if "RAM" in self._telem_labels:
            self._add_tooltip(self._telem_labels["RAM"], "Active system memory vs. 24GB capacity (DDR5 5200 MT/s)")
        if "GPU" in self._telem_labels:
            self._add_tooltip(self._telem_labels["GPU"], "NVIDIA GeForce RTX 5050 Laptop GPU (Temp °C | Core Load % | VRAM)")
        if "PWR" in self._telem_labels:
            self._add_tooltip(self._telem_labels["PWR"], "Board power draw, battery percentage, and AC/battery power state")

        self._start_time = time.monotonic()
        self._event_count = 0
        self._hw_tick_counter = 0

        # Trigger immediate hardware telemetry read on initialization
        self.root.after(100, self._update_hardware_telemetry)

    # ── Header & card construction helpers ──────────────────────────────
    def _build_panel_title(self, parent: tk.Frame, title: str) -> None:
        header_frame = tk.Frame(parent, bg=_C["panel"])
        header_frame.pack(fill="x", padx=8, pady=(8, 4))
        tk.Label(header_frame, text=f"┌── {title} ", fg=_C["cyan"], bg=_C["panel"],
                 font=self._fn_header, anchor="w").pack(side="left")
        tk.Label(header_frame, text="─" * 8, fg=_C["cyan_dim"], bg=_C["panel"],
                 font=self._fn_small, anchor="w").pack(side="left", fill="x", expand=True)

    def _add_section_header(self, parent: tk.Frame, subtitle: str) -> None:
        hdr = tk.Frame(parent, bg=_C["panel"])
        hdr.pack(fill="x", padx=8, pady=(6, 2))
        tk.Label(hdr, text=f"▸ {subtitle}", fg=_C["cyan_dim"], bg=_C["panel"],
                 font=self._fn_small, anchor="w").pack(side="left")

    def _add_kv_row(self, parent: tk.Frame, key: str, default: str) -> tk.Label:
        row = tk.Frame(parent, bg=_C["panel"])
        row.pack(fill="x", padx=8, pady=1)
        tk.Label(row, text=f"{key}:", fg=_C["text_dim"], bg=_C["panel"],
                 font=self._fn_small, width=8, anchor="w").pack(side="left")
        val = tk.Label(row, text=default, fg=_C["text"], bg=_C["panel"],
                       font=self._fn_label, anchor="w")
        val.pack(side="left", fill="x", expand=True)
        return val

    def _add_tooltip(self, widget: tk.Widget, text: str) -> None:
        tip: Optional[tk.Toplevel] = None
        def show(event: tk.Event) -> None:
            nonlocal tip
            tip = tk.Toplevel(widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 12}")
            tk.Label(tip, text=text, bg="#0d2338", fg=_C["text"],
                     font=self._fn_small, padx=8, pady=4, relief="solid",
                     borderwidth=1).pack()
        def hide(_: tk.Event) -> None:
            nonlocal tip
            if tip:
                tip.destroy()
                tip = None
        widget.bind("<Enter>", show)
        widget.bind("<Leave>", hide)

    def _show_help(self) -> None:
        from tkinter import messagebox
        messagebox.showinfo(
            "J.A.R.V.I.S. Command & Voice Shortcuts",
            "Available Hotkeys:\n\n"
            "• Ctrl + Alt + J : Toggle wake-word / voice listener\n"
            "• Ctrl + Alt + M : Mute / unmute audio speech output\n"
            "• Esc : Immediate emergency abort & speech silence\n"
            "• Tab : Cycle keyboard focus\n\n"
            "Voice Commands:\n"
            "• Say 'Jarvis, open YouTube in Chrome'\n"
            "• Say 'Jarvis, switch to coding mode'\n"
            "• Say 'Jarvis, snap window left'\n"
            "• Natural conversation with 8-second follow-up window",
            parent=self.root,
        )

    def _cycle_focus(self, event: tk.Event) -> str:
        try:
            idx = self._focusables.index(event.widget)
        except ValueError:
            idx = -1
        nxt = (idx + 1) % len(self._focusables)
        self._focusables[nxt].focus_set()
        return "break"

    # ────────────────────────────────────────────────────────────────────
    # Public API — identical signatures to classic HUD
    # ────────────────────────────────────────────────────────────────────
    def set_text_handler(self, callback: Callable[[str], None]) -> None:
        self._on_text = callback

    def set_voice_handler(self, callback: Callable[[], None]) -> None:
        self._on_voice_toggle = callback

    def set_stop_handler(self, callback: Callable[[], None]) -> None:
        """Register a callback for the UI STOP button and Escape key."""
        self._on_stop = callback

    def set_sandbox_handler(self, callback: Callable[[], None]) -> None:
        """Register a callback when the user clicks the Sandbox button or pill."""
        self._on_sandbox_toggle = callback

    def set_sandbox_enabled(self, enabled: bool) -> None:
        """Update live sandbox visual badges and buttons across the HUD."""
        self.events.put(("sandbox", "1" if enabled else "0"))

    def _trigger_sandbox_toggle(self) -> None:
        """Handle sandbox toggle click and dispatch to registered callback."""
        if self._on_sandbox_toggle and callable(self._on_sandbox_toggle):
            try:
                self._on_sandbox_toggle()
            except Exception as exc:
                self.post_log(f"Sandbox toggle error: {exc}")
        else:
            current = self.sandbox_enabled.get()
            self.set_sandbox_enabled(not current)

    def set_voice_enabled(self, enabled: bool) -> None:
        self.voice_button.configure(
            text="🎤 VOICE: ON (say 'Jarvis, …')" if enabled else "🎤 VOICE: OFF",
            fg=_C["green"] if enabled else _C["cyan"])
        self.privacy.set("MICROPHONE: ACTIVE — wake-word listening" if enabled else "MICROPHONE: OFF")
        self._lbl_privacy.configure(fg=_C["amber"] if enabled else _C["red"])
        self._telem_labels["VOICE"].configure(text="CONTINUOUS" if enabled else "OFF",
                                              fg=_C["green"] if enabled else _C["text_dim"])
        if "MIC" in self._telem_labels:
            self._telem_labels["MIC"].configure(
                text="ACTIVE (16kHz)" if enabled else "OFF",
                fg=_C["green"] if enabled else _C["text_dim"],
            )

    def post_mic_level(self, level: float) -> None:
        """Forward real-time normalized microphone input level (0.0 to 1.0) to HUD visualizer."""
        self.events.put(("mic_level", str(level)))

    def post_mic_info(self, info: str) -> None:
        """Update active microphone telemetry readout."""
        self.events.put(("mic", info))

    def post_status(self, status: str) -> None:
        self.events.put(("status", status))

    def post_log(self, message: str) -> None:
        self.events.put(("log", message))

    def post_timeline(self, stage: str, detail: str) -> None:
        self.events.put(("timeline", f"{stage}|{detail}"))

    def post_context(self, context: str) -> None:
        self.events.put(("context", context))

    def post_model(self, name: str) -> None:
        self.events.put(("model", name))

    def post_mode(self, mode: str) -> None:
        self.events.put(("mode", mode))

    def set_model_switch_handler(self, callback: Callable[[str, Optional[str]], None]) -> None:
        self._on_model_switch = callback

    def set_privacy_handlers(
        self,
        *,
        status_cb: Optional[Callable[[], dict]] = None,
        mode_cb: Optional[Callable[[str], None]] = None,
        revoke_cb: Optional[Callable[[], None]] = None,
    ) -> None:
        self._on_privacy_status = status_cb
        self._on_privacy_mode_change = mode_cb
        self._on_privacy_revoke = revoke_cb

    def ask_cloud_consent(self, req: Any) -> Any:
        """Thread-safe modal Cloud Privacy Consent dialog."""
        import threading
        from core.security.cloud_consent import CloudConsentResponse

        result_holder: list[CloudConsentResponse] = []
        done_evt = threading.Event()

        def _render() -> None:
            dlg = tk.Toplevel(self.root)
            dlg.title("J.A.R.V.I.S. — Cloud Privacy & Consent")
            dlg.configure(bg=_C["bg"])
            dlg.geometry("540x380")
            dlg.transient(self.root)
            dlg.grab_set()

            tk.Label(dlg, text="CLOUD DATA TRANSMISSION CONSENT", fg=_C["cyan"], bg=_C["bg"],
                     font=self._fn_header, anchor="w").pack(fill="x", padx=14, pady=(12, 4))

            provider = getattr(req, "provider", "cloud")
            model = getattr(req, "model", "unknown")
            categories = list(getattr(req, "categories", []) or [])
            reason = getattr(req, "reason", str(req))
            summary = getattr(req, "transmission_summary", "")

            info_box = tk.Frame(dlg, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
            info_box.pack(fill="both", expand=True, padx=14, pady=6)

            for k, v in [
                ("Why:", reason),
                ("Provider:", f"{provider} ({model})"),
                ("Categories:", ", ".join(categories) if categories else "ordinary_chat"),
                ("Payload:", summary or "Protected conversation context (raw secrets excluded)"),
            ]:
                row = tk.Frame(info_box, bg=_C["panel"])
                row.pack(fill="x", padx=10, pady=4)
                tk.Label(row, text=k, fg=_C["cyan_dim"], bg=_C["panel"], font=self._fn_small, width=12, anchor="nw").pack(side="left")
                tk.Label(row, text=v, fg=_C["text"], bg=_C["panel"], font=self._fn_small, wraplength=370, justify="left", anchor="w").pack(side="left", fill="x", expand=True)

            remember_var = tk.BooleanVar(value=False)
            expiry_var = tk.StringVar(value="30 days")
            opt_row = tk.Frame(dlg, bg=_C["bg"])
            opt_row.pack(fill="x", padx=14, pady=4)
            tk.Checkbutton(opt_row, text="Remember my choice", variable=remember_var,
                           fg=_C["text"], bg=_C["bg"], selectcolor=_C["panel"],
                           activebackground=_C["bg"], font=self._fn_small).pack(side="left")
            tk.Label(opt_row, text="Expiry:", fg=_C["text_dim"], bg=_C["bg"], font=self._fn_small).pack(side="left", padx=(14, 4))
            ttk.Combobox(opt_row, textvariable=expiry_var, state="readonly", width=10,
                         values=["7 days", "30 days", "90 days", "Never"]).pack(side="left")

            def _parse_days() -> Optional[int]:
                val = expiry_var.get().strip().lower()
                if val.startswith("7"):
                    return 7
                if val.startswith("30"):
                    return 30
                if val.startswith("90"):
                    return 90
                return None

            def _finish(decision: str) -> None:
                eff = "remember" if (decision == "allow_once" and remember_var.get()) else decision
                result_holder.append(
                    CloudConsentResponse(
                        decision=eff,
                        remember_categories=categories,
                        remember_provider=provider,
                        expiry_days=_parse_days(),
                    )
                )
                dlg.destroy()
                done_evt.set()

            dlg.protocol("WM_DELETE_WINDOW", lambda: _finish("deny_local"))

            btn_row = tk.Frame(dlg, bg=_C["bg"])
            btn_row.pack(fill="x", padx=14, pady=(6, 12))
            tk.Button(btn_row, text="Allow Once", command=lambda: _finish("allow_once"),
                      bg=_C["panel"], fg=_C["cyan"], relief="flat", font=self._fn_small, padx=8, pady=5).pack(side="left", padx=2)
            tk.Button(btn_row, text="Allow for This Session", command=lambda: _finish("allow_session"),
                      bg="#0e3a4c", fg=_C["cyan_glow"], relief="flat", font=self._fn_small, padx=8, pady=5).pack(side="left", padx=2)
            tk.Button(btn_row, text="Save Preference", command=lambda: _finish("remember"),
                      bg="#103d2a", fg=_C["green"], relief="flat", font=self._fn_small, padx=8, pady=5).pack(side="left", padx=2)
            tk.Button(btn_row, text="Deny & Use Local", command=lambda: _finish("deny_local"),
                      bg="#331600", fg=_C["amber"], relief="flat", font=self._fn_small, padx=8, pady=5).pack(side="right", padx=2)

        if threading.current_thread() is threading.main_thread():
            _render()
            self.root.wait_window() if not done_evt.is_set() else None
        else:
            self.root.after(0, _render)
            done_evt.wait(timeout=120.0)

        return result_holder[0] if result_holder else CloudConsentResponse(decision="deny_local")

    def open_privacy_settings(self) -> None:
        """Open the Cloud Privacy & Consent Settings dialog."""
        snap = self._on_privacy_status() if getattr(self, "_on_privacy_status", None) else {"mode": "ask_every_time", "allowed_providers": {}, "session_grants": {}}
        dlg = tk.Toplevel(self.root)
        dlg.title("J.A.R.V.I.S. — Cloud Privacy & Consent Settings")
        dlg.configure(bg=_C["bg"])
        dlg.geometry("520x360")
        dlg.transient(self.root)

        tk.Label(dlg, text="CLOUD PRIVACY & CONSENT SETTINGS", fg=_C["cyan"], bg=_C["bg"],
                 font=self._fn_header, anchor="w").pack(fill="x", padx=14, pady=(12, 6))

        mode_var = tk.StringVar(value=str(snap.get("mode", "ask_every_time")))
        local_only_var = tk.BooleanVar(value=mode_var.get() == "local_only")

        mode_frame = tk.Frame(dlg, bg=_C["panel"], highlightbackground=_C["panel_edge"], highlightthickness=1)
        mode_frame.pack(fill="x", padx=14, pady=6)
        tk.Label(mode_frame, text="Consent Mode:", fg=_C["cyan_dim"], bg=_C["panel"], font=self._fn_small).pack(side="left", padx=8, pady=8)
        mode_combo = ttk.Combobox(
            mode_frame,
            textvariable=mode_var,
            state="readonly",
            width=22,
            values=["ask_every_time", "allow_session", "remember", "local_only"],
        )
        mode_combo.pack(side="left", padx=6, pady=8)

        def _apply_mode(_e: object = None) -> None:
            chosen = mode_var.get()
            local_only_var.set(chosen == "local_only")
            if getattr(self, "_on_privacy_mode_change", None):
                self._on_privacy_mode_change(chosen)

        mode_combo.bind("<<ComboboxSelected>>", _apply_mode)

        def _toggle_local_only() -> None:
            chosen = "local_only" if local_only_var.get() else "ask_every_time"
            mode_var.set(chosen)
            if getattr(self, "_on_privacy_mode_change", None):
                self._on_privacy_mode_change(chosen)

        tk.Checkbutton(
            mode_frame, text="Local-Only Switch", variable=local_only_var, command=_toggle_local_only,
            fg=_C["amber"], bg=_C["panel"], selectcolor=_C["bg"], activebackground=_C["panel"], font=self._fn_small,
        ).pack(side="right", padx=8)

        details = tk.Text(dlg, bg=_C["panel"], fg=_C["text"], font=self._fn_small, height=10, relief="flat")
        details.pack(fill="both", expand=True, padx=14, pady=6)

        def _render_details(cur_snap: dict) -> None:
            lines = [f"Current Mode: {cur_snap.get('mode', 'ask_every_time')}", ""]
            provs = cur_snap.get("allowed_providers") or {}
            if provs:
                lines.append("Persisted Provider Permissions:")
                for p, info in provs.items():
                    exp = info.get("expires_at")
                    exp_txt = "Expired" if info.get("expired") else (time.strftime("%Y-%m-%d", time.localtime(exp)) if exp else "Never")
                    lines.append(f"  - {p}: categories={', '.join(info.get('categories') or [])} | expiry={exp_txt}")
            else:
                lines.append("Persisted Provider Permissions: None")
            sess = cur_snap.get("session_grants") or {}
            lines.append("")
            lines.append(f"Active Session Grants: {sess if sess else 'None'}")
            lines.append("")
            lines.append("Hard-Blocked (Never Sent to Cloud): passwords, API keys, tokens, .env, .ssh/private keys.")
            details.configure(state="normal")
            details.delete("1.0", tk.END)
            details.insert("1.0", "\n".join(lines))
            details.configure(state="disabled")

        _render_details(snap)

        btn_row = tk.Frame(dlg, bg=_C["bg"])
        btn_row.pack(fill="x", padx=14, pady=(4, 12))

        def _revoke_all() -> None:
            if getattr(self, "_on_privacy_revoke", None):
                self._on_privacy_revoke()
            mode_var.set("ask_every_time")
            local_only_var.set(False)
            new_snap = self._on_privacy_status() if getattr(self, "_on_privacy_status", None) else {"mode": "ask_every_time", "allowed_providers": {}, "session_grants": {}}
            _render_details(new_snap)

        tk.Button(btn_row, text="Revoke All Permissions", command=_revoke_all,
                  bg="#331600", fg=_C["red"], relief="flat", font=self._fn_small, padx=10, pady=5).pack(side="left")
        tk.Button(btn_row, text="Close", command=dlg.destroy,
                  bg=_C["panel"], fg=_C["cyan"], relief="flat", font=self._fn_small, padx=10, pady=5).pack(side="right")

    def post_ai_status(self, status_tag: str, model_name: str, provider: str, detail: str = "") -> None:
        import json
        self.events.put((
            "ai_status",
            json.dumps({
                "status": status_tag,
                "model": model_name,
                "provider": provider,
                "detail": detail,
            }),
        ))

    def update_model_choices(
        self,
        local_models: List[str],
        cloud_models: List[str],
        current_mode: str,
        current_model: str = "",
    ) -> None:
        import json
        self.events.put((
            "model_choices",
            json.dumps({
                "local": list(local_models),
                "cloud": list(cloud_models),
                "mode": current_mode,
                "current_model": current_model,
            }),
        ))

    def _select_ai_mode(self, mode: str) -> None:
        mode_up = mode.upper()
        self._ai_mode_var.set(mode_up)
        self._refresh_ai_buttons(mode_up)
        chosen: Optional[str] = None
        if mode_up == "LOCAL":
            self._model_combo["values"] = self._local_models_cache or ["(no local models detected)"]
            chosen = self._local_models_cache[0] if self._local_models_cache else None
            self._ai_model_var.set(chosen or "(no local models detected)")
        elif mode_up == "ONLINE":
            self._model_combo["values"] = self._cloud_models_cache or ["(configure OpenRouter model)"]
            chosen = self._cloud_models_cache[0] if self._cloud_models_cache else None
            self._ai_model_var.set(chosen or "(configure OpenRouter model)")
        else:
            self._model_combo["values"] = ["Auto (HybridRouter)"] + self._local_models_cache + self._cloud_models_cache
            self._ai_model_var.set("Auto (HybridRouter)")
        if self._on_model_switch:
            self._on_model_switch(mode_up, chosen)

    def _on_combo_model_selected(self, _event: object = None) -> None:
        val = self._ai_model_var.get().strip()
        if not val or val.startswith("("):
            return
        if val == "Auto (HybridRouter)":
            self._select_ai_mode("AUTO")
            return
        mode_up = self._ai_mode_var.get().upper()
        if mode_up == "AUTO":
            mode_up = "ONLINE" if val in self._cloud_models_cache else "LOCAL"
            self._ai_mode_var.set(mode_up)
            self._refresh_ai_buttons(mode_up)
        if self._on_model_switch:
            self._on_model_switch(mode_up, val)

    def _refresh_ai_buttons(self, mode_up: str) -> None:
        mapping = {
            "LOCAL": self._btn_ai_local,
            "ONLINE": self._btn_ai_online,
            "AUTO": self._btn_ai_auto,
        }
        for key, btn in mapping.items():
            if key == mode_up:
                btn.configure(bg="#0e3a4c", fg=_C["cyan_glow"], highlightbackground=_C["cyan"])
            else:
                btn.configure(bg=_C["panel"], fg=_C["text_dim"], highlightbackground=_C["panel_edge"])

    def post_model_health(self, snapshot: dict) -> None:
        """Post a model health snapshot dictionary into the HUD event stream."""
        import json
        try:
            self.events.put(("model_health", json.dumps(snapshot)))
        except Exception:
            pass

    def post_boot_stage(self, stage_info: dict | Any) -> None:
        """Post a boot stage update into the HUD event stream."""
        import json
        if hasattr(stage_info, "to_dict"):
            stage_dict = stage_info.to_dict()
        elif isinstance(stage_info, dict):
            stage_dict = stage_info
        else:
            stage_dict = {"stage": str(stage_info), "status": "READY", "detail": "", "elapsed_ms": 0}
        self.events.put(("boot_stage", json.dumps(stage_dict)))

    def post_boot_complete(self) -> None:
        """Signal that subsystem boot sequence has finished."""
        self.events.put(("boot_complete", "1"))

    def set_reduced_motion(self, reduced: bool) -> None:
        """Dynamically toggle reduced motion mode."""
        self.reduced_motion = bool(reduced)
        self._TICK_MS = 66 if self.reduced_motion else 16
        self._schedule_tick()

    def confirm(self, prompt: str) -> bool:
        from tkinter import messagebox
        return messagebox.askyesno("J.A.R.V.I.S. — CONFIRMATION REQUIRED", prompt,
                                   parent=self.root)

    # ── private callbacks ───────────────────────────────────────────────
    def _toggle_voice(self) -> None:
        if self._on_voice_toggle:
            self._on_voice_toggle()

    def _trigger_stop(self) -> None:
        """Trigger emergency stop callback, halt speech, and dampen visual energy."""
        self._on_stop_triggered = True
        self._wave_energy = 0.0
        self._spin_momentum = 0.1
        self.status.set("IDLE")
        self._update_status_colours()
        if self._on_stop and callable(self._on_stop):
            try:
                self._on_stop()
            except Exception as exc:
                self.post_log(f"Stop handler error: {exc}")
        else:
            self.post_log("Stop requested (no handler registered).")

    def _submit_text(self, _event: object) -> None:
        text = self.entry.get().strip()
        if text and self._on_text:
            self.entry.delete(0, tk.END)
            self._on_text(text)

    def _toggle_log_panel(self) -> None:
        if self._log_panel_visible:
            self._log_frame.pack_forget()
            self._btn_log.configure(text="▼ LOG")
        else:
            self._log_frame.pack(fill="x", side="bottom", padx=6, pady=(0, 2),
                                 before=self._bottom)
            self._btn_log.configure(text="▲ LOG")
        self._log_panel_visible = not self._log_panel_visible

    # ────────────────────────────────────────────────────────────────────
    # Animation tick (runs on Tk main thread)
    # ────────────────────────────────────────────────────────────────────
    def _tick(self) -> None:
        while not self.events.empty():
            kind, value = self.events.get_nowait()
            self._event_count += 1
            if kind == "status":
                self.status.set(value)
                if value in ("ACTING", "THINKING"):
                    self._task.set(value.lower().capitalize() + "…")
                elif value == "IDLE":
                    self._task.set("No active task")
                self._update_status_colours()
            elif kind == "context":
                self.context.set(value)
            elif kind == "model":
                self._model_name.set(value)
                self._telem_labels["MODEL"].configure(text=value[:22])
            elif kind == "mode":
                self._mode_var.set(f"MODE: {value.upper()}")
            elif kind == "timeline":
                parts = value.split("|", 1)
                stage = parts[0].upper()
                detail = parts[1] if len(parts) > 1 else ""
                ts = time.strftime("%H:%M:%S")
                self._actions.append((ts, stage, detail))
                if len(self._actions) > 50:
                    self._actions = self._actions[-50:]
                self._refresh_actions()
                if stage == "VERIFIED":
                    self._verify.set(detail[:80])
                self._append_log(f"[{ts}] [{stage}] {detail}")
            elif kind == "log":
                self._append_log(value)
            elif kind == "sandbox":
                is_on = (value == "1")
                self.sandbox_enabled.set(is_on)
                txt = "🛡️ SANDBOX: ON" if is_on else "⚠️ SANDBOX: OFF"
                fg_col = _C["cyan"] if is_on else _C["amber"]
                bg_btn = "#0a2533" if is_on else "#331600"
                border_col = _C["panel_edge"] if is_on else "#803d00"
                self._lbl_sandbox.configure(text=txt, fg=fg_col)
                self._sandbox_pill.configure(highlightbackground=border_col)
                self._btn_sandbox.configure(text=txt, fg=fg_col, bg=bg_btn, highlightbackground=border_col)
                if "SANDBOX" in self._telem_labels:
                    self._telem_labels["SANDBOX"].configure(
                        text="ON (GUARDED)" if is_on else "OFF (UNRESTRICTED)",
                        fg=fg_col,
                    )
            elif kind == "mic":
                if "MIC" in self._telem_labels:
                    is_active = any(tok in value.upper() for tok in ["ACTIVE", "ONLINE", "16K"])
                    self._telem_labels["MIC"].configure(
                        text=value[:22],
                        fg=_C["green"] if is_active else _C["text_dim"],
                    )
            elif kind == "mic_level":
                try:
                    self._mic_level = max(0.0, min(1.0, float(value)))
                except ValueError:
                    self._mic_level = 0.0
            elif kind == "model_health":
                try:
                    import json
                    self._render_model_health_data(json.loads(value))
                except Exception:
                    pass
            elif kind == "boot_stage":
                try:
                    import json
                    data = json.loads(value)
                    stage_name = data.get("stage", "")
                    self._boot_stages[stage_name] = data
                    self._boot_active = True
                except Exception:
                    pass
            elif kind == "boot_complete":
                self._boot_complete = True
            elif kind == "ai_status":
                try:
                    import json
                    info = json.loads(value)
                    tag = str(info.get("status", "AUTO")).upper()
                    model = str(info.get("model", "—"))
                    prov = str(info.get("provider", ""))
                    detail = str(info.get("detail", ""))
                    self._ai_status_var.set(tag)
                    col_map = {
                        "LOCAL": _C["green"],
                        "ONLINE": _C["amber"],
                        "AUTO": _C["cyan"],
                        "OFFLINE": "#ff9f43",
                        "ERROR": _C["red"],
                    }
                    col = col_map.get(tag, _C["cyan"])
                    self._lbl_ai_status.configure(fg=col)
                    self._ai_status_pill.configure(highlightbackground=col)
                    active_txt = f"Active: {model}" + (f" ({prov})" if prov else "") + (f" — {detail}" if detail else "")
                    self._ai_active_var.set(active_txt[:72])
                except Exception:
                    pass
            elif kind == "model_choices":
                try:
                    import json
                    info = json.loads(value)
                    self._local_models_cache = list(info.get("local") or [])
                    self._cloud_models_cache = list(info.get("cloud") or [])
                    mode_up = str(info.get("mode", "AUTO")).upper()
                    cur_model = str(info.get("current_model") or "")
                    self._ai_mode_var.set(mode_up)
                    self._refresh_ai_buttons(mode_up)
                    if mode_up == "LOCAL":
                        vals = self._local_models_cache or ["(no local models detected)"]
                        self._model_combo["values"] = vals
                        self._ai_model_var.set(cur_model if cur_model in vals else vals[0])
                    elif mode_up == "ONLINE":
                        vals = self._cloud_models_cache or ["(configure OpenRouter model)"]
                        self._model_combo["values"] = vals
                        self._ai_model_var.set(cur_model if cur_model in vals else vals[0])
                    else:
                        self._model_combo["values"] = ["Auto (HybridRouter)"] + self._local_models_cache + self._cloud_models_cache
                        self._ai_model_var.set("Auto (HybridRouter)")
                except Exception:
                    pass

        # Update clock + uptime
        self._lbl_time.configure(text=time.strftime("%H:%M:%S"))
        elapsed = int(time.monotonic() - self._start_time)
        m, s = divmod(elapsed, 60)
        h, m = divmod(m, 60)
        self._telem_labels["UPTIME"].configure(text=f"{h:02d}h {m:02d}m {s:02d}s")
        self._telem_labels["EVENTS"].configure(text=str(self._event_count))

        # Delta-time calculation (60 FPS discipline)
        now = time.monotonic()
        dt = min(0.05, max(0.001, now - self._last_tick_time))
        self._last_tick_time = now
        self._dt = dt

        # Smooth microphone RMS level with exponential attack/decay
        mic_target = self._mic_level
        mic_decay = 24.0 if mic_target > self._mic_level_smoothed else 8.0
        self._mic_level_smoothed = mic_target + (self._mic_level_smoothed - mic_target) * math.exp(-mic_decay * dt)

        # Smooth waveform energy
        st = self.status.get()
        if self._on_stop_triggered:
            wave_target = 0.0
            decay = 30.0
            if self._wave_energy < 0.02:
                self._on_stop_triggered = False
        else:
            wave_target = 1.0 if st in ("LISTENING", "SPEAKING", "ACTING", "THINKING") else 0.25
            decay = 10.0
        self._wave_energy = wave_target + (self._wave_energy - wave_target) * math.exp(-decay * dt)

        # Rotational and phase physics with dt
        if not self.reduced_motion:
            spin_target = 3.2 if st in ("SPEAKING", "THINKING") else (2.0 if st == "ACTING" else 0.8)
            self._spin_momentum = spin_target + (self._spin_momentum - spin_target) * math.exp(-8.0 * dt)
            self._ring_angle = (self._ring_angle + self._spin_momentum * 60.0 * dt) % 360.0
            self._phase += 2.6 * dt
        else:
            self._ring_angle = 0.0
            self._phase = 0.0

        # Boot transition interpolation
        if self._boot_complete and self._boot_transition < 1.0:
            self._boot_transition = min(1.0, self._boot_transition + 3.2 * dt)
            if self._boot_transition >= 1.0:
                self._boot_active = False

        self._draw_core()
        self._draw_waveform()

        # Update dynamic hardware telemetry periodically (every 1.0s)
        self._hw_tick_counter = getattr(self, "_hw_tick_counter", 0) + 1
        hw_interval = 15 if self.reduced_motion else 60
        if self._hw_tick_counter % hw_interval == 0:
            self._update_hardware_telemetry()
        if self._hw_tick_counter % (hw_interval * 2) == 0:
            self._update_model_telemetry()

        self._schedule_tick()

    def _schedule_tick(self) -> None:
        """Schedule next UI tick, ensuring timers never multiply into an event storm."""
        if getattr(self, "_tick_timer_id", None):
            try:
                self.root.after_cancel(self._tick_timer_id)
            except Exception:
                pass
        try:
            self._tick_timer_id = self.root.after(self._TICK_MS, self._tick)
        except Exception:
            self._tick_timer_id = None

    def _update_hardware_telemetry(self) -> None:
        """Fetch latest snapshot from HardwareMonitor and update UI telemetry cards."""
        try:
            from core.hardware_monitor import get_hardware_monitor
            snap = get_hardware_monitor().get_snapshot()

            # CPU: Core load % and GHz
            if "CPU" in self._telem_labels:
                freq = f" @ {snap.cpu.current_ghz:.1f}GHz" if snap.cpu.current_ghz > 0 else ""
                cpu_col = _C["red"] if snap.cpu.health_status == "HIGH LOAD" else (_C["amber"] if snap.cpu.health_status == "ELEVATED" else _C["cyan"])
                self._telem_labels["CPU"].configure(text=f"{snap.cpu.load_percent:.0f}%{freq}", fg=cpu_col)

            # RAM: Used/Total GB and %
            if "RAM" in self._telem_labels:
                ram_col = _C["red"] if snap.ram.used_percent >= 90 else (_C["amber"] if snap.ram.used_percent >= 80 else _C["text"])
                self._telem_labels["RAM"].configure(
                    text=f"{snap.ram.used_gb:.1f}/{snap.ram.total_gb:.1f}GB ({snap.ram.used_percent:.0f}%)",
                    fg=ram_col,
                )

            # GPU: NVIDIA RTX 5050 (Temp, Core %, VRAM)
            if "GPU" in self._telem_labels:
                if snap.gpu.is_nvidia:
                    t_str = f"{int(snap.gpu.temp_c)}°C" if snap.gpu.temp_c is not None else "N/A"
                    gpu_col = _C["red"] if snap.gpu.is_critical else (_C["amber"] if snap.gpu.is_warning else _C["cyan"])
                    self._telem_labels["GPU"].configure(
                        text=f"{t_str} | {snap.gpu.core_util_percent:.0f}% | {snap.gpu.vram_used_gb:.1f}GB",
                        fg=gpu_col,
                    )
                else:
                    self._telem_labels["GPU"].configure(text="OFFLINE", fg=_C["text_dim"])

            # Power Draw & Battery Status
            if "PWR" in self._telem_labels:
                p_str = f"{snap.gpu.power_watts:.1f}W" if snap.gpu.power_watts is not None else "—"
                b_str = f"{snap.system.battery_percent:.0f}%" if snap.system.battery_percent is not None else "—"
                ac_str = "AC" if snap.system.power_plugged else "BAT"
                self._telem_labels["PWR"].configure(text=f"{p_str} | {b_str} [{ac_str}]", fg=_C["cyan_dim"])

        except Exception:
            pass

    def _update_model_telemetry(self) -> None:
        """Fetch latest snapshot from ModelHealthTracker and update UI telemetry cards."""
        try:
            from core.model_health import get_model_health_tracker
            tracker = get_model_health_tracker()
            snap = tracker.get_snapshot()
            online = tracker.is_server_online()
            if "OLLAMA" in self._telem_labels:
                self._telem_labels["OLLAMA"].configure(
                    text="ONLINE (127.0.0.1)" if online else "OFFLINE",
                    fg=_C["green"] if online else _C["red"],
                )
            if snap:
                raw_dict = {name: info.to_dict() for name, info in snap.items()}
                self._render_model_health_data(raw_dict)
        except Exception:
            pass

    def _render_model_health_data(self, data: dict) -> None:
        """Render model health snapshot into FAST, HEAVY, and BACKUP telemetry rows."""
        try:
            from config import SETTINGS
            fast_target = getattr(SETTINGS, "fast_model", "qwen2.5-coder:7b")
            heavy_target = getattr(SETTINGS, "heavy_model", "qwen3.8-27b-64k:latest")
        except Exception:
            fast_target = "qwen2.5-coder:7b"
            heavy_target = "qwen3.8-27b-64k:latest"

        def _format_entry(info: dict) -> tuple[str, str]:
            status = info.get("status", "UNKNOWN")
            lat = info.get("latency_ms")
            vram = info.get("vram_gb", 0)
            lat_str = f" | {lat:.0f}ms" if lat is not None else ""
            if status == "LOADED IN MEMORY":
                v_str = f" ({vram:.1f}GB VRAM)" if vram > 0 else ""
                return f"LOADED{v_str}{lat_str}", _C["green"]
            elif status == "AVAILABLE":
                return f"AVAIL{lat_str}", _C["cyan"]
            elif status == "MISSING":
                return "MISSING (NOT PULLED)", _C["amber_dim"]
            elif status == "ERROR / UNREACHABLE":
                return "UNREACHABLE", _C["red"]
            return f"{status[:12]}{lat_str}", _C["text_dim"]

        # Fast model
        if "FAST_MODEL" in self._telem_labels:
            info = data.get(fast_target) or next((v for v in data.values() if v.get("role") == "FAST TIER"), None)
            if info:
                txt, col = _format_entry(info)
                self._telem_labels["FAST_MODEL"].configure(text=txt, fg=col)

        # Heavy model
        if "HEAVY_MODEL" in self._telem_labels:
            info = data.get(heavy_target) or next((v for v in data.values() if v.get("role") == "HEAVY TIER"), None)
            if info:
                txt, col = _format_entry(info)
                self._telem_labels["HEAVY_MODEL"].configure(text=txt, fg=col)

        # Backup / fallback model
        if "BACKUP_MODEL" in self._telem_labels:
            info = next((v for v in data.values() if v.get("role") == "FALLBACK" and v.get("name") not in (fast_target, heavy_target)), None)
            if not info:
                info = next((v for v in data.values() if v.get("name") not in (fast_target, heavy_target)), None)
            if info:
                short_name = info.get("name", "").split(":")[0][:10]
                txt, col = _format_entry(info)
                self._telem_labels["BACKUP_MODEL"].configure(text=f"{short_name} {txt}", fg=col)

    # ── Status colours ──────────────────────────────────────────────────
    def _update_status_colours(self) -> None:
        st = self.status.get()
        if st == "CONFIRMATION REQUIRED":
            self._lbl_status.configure(fg=_C["red"])
            self._safety.set("⚠ CONFIRM")
            self._lbl_safety.configure(fg=_C["amber"])
        elif st == "ACTING":
            self._lbl_status.configure(fg=_C["amber"])
            self._safety.set("ACTIVE")
            self._lbl_safety.configure(fg=_C["amber"])
        elif st == "SPEAKING":
            self._lbl_status.configure(fg=_C["cyan_glow"])
            self._safety.set("SAFE")
            self._lbl_safety.configure(fg=_C["green"])
        else:
            self._lbl_status.configure(fg=_C["amber"])
            self._safety.set("SAFE")
            self._lbl_safety.configure(fg=_C["green"])

    # ── Arc-core drawing (concentric reticle & reactor) ──────────────────
    def _draw_core(self) -> None:
        c = self._core_canvas
        c.delete("core")
        w = c.winfo_width()
        h = c.winfo_height()
        if w < 10 or h < 10:
            return
        cx, cy = w // 2, h // 2

        # ── Boot sequence overlay ───────────────────────────────────────
        if self._boot_active and self._boot_transition < 1.0:
            self._draw_boot_overlay(cx, cy, w, h)
            return

        st = self.status.get()
        vis = _STATE_VISUAL.get(st, _STATE_VISUAL["IDLE"])
        core_col, ring_col, label = vis

        r = self._CORE_R
        scale = min(w / 520, h / 420, 1.45)
        r = int(r * scale)

        # Reduced motion: render clean static high-contrast technical reticle
        if self.reduced_motion:
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=ring_col, width=2, tags="core")
            inner_r = int(r * 0.6)
            c.create_oval(cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r,
                          outline=core_col, fill=_C["bg"], width=1.5, tags="core")
            dot_r = int(r * 0.2)
            c.create_oval(cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r,
                          fill=core_col, outline="", tags="core")
            c.create_text(cx, max(22, cy - r - self._RING_GAP * 4.6),
                          text="— J · A · R · V · I · S —", fill=_C["cyan"],
                          font=self._fn_title, tags="core")
            lbl_y = cy + r + self._RING_GAP * 4.4
            c.create_text(cx, lbl_y, text=label, fill=core_col,
                          font=self._fn_big, tags="core")
            c.create_line(cx - 45, lbl_y + 16, cx + 45, lbl_y + 16,
                          fill=core_col, width=1.5, tags="core")
            return

        # 1. Outer graduation tick ring
        n_ticks = 24
        r_ticks_inner = int(r + self._RING_GAP * 2.8)
        r_ticks_outer = int(r + self._RING_GAP * 3.4)
        for i in range(n_ticks):
            angle = math.radians(i * (360 / n_ticks))
            is_major = (i % 6 == 0)
            len_bonus = 4 if is_major else 0
            x1 = cx + math.cos(angle) * r_ticks_inner
            y1 = cy + math.sin(angle) * r_ticks_inner
            x2 = cx + math.cos(angle) * (r_ticks_outer + len_bonus)
            y2 = cy + math.sin(angle) * (r_ticks_outer + len_bonus)
            col = ring_col if is_major else _C["cyan_faint"]
            c.create_line(x1, y1, x2, y2, fill=col, width=1.5 if is_major else 1, tags="core")

        # 2. Outer reticle brackets [  ]
        r_bracket = int(r + self._RING_GAP * 3.8)
        for a_deg in (45, 135, 225, 315):
            rad = math.radians(a_deg)
            bx, by = cx + math.cos(rad) * r_bracket, cy + math.sin(rad) * r_bracket
            c.create_text(bx, by, text="┼", fill=_C["cyan_dim"], font=self._fn_small, tags="core")

        # 3. Outer pulsing orbital ring
        pulse = 1.0 + 0.06 * math.sin(self._phase * 2.5)
        r_outer = int((r + self._RING_GAP * 2) * pulse)
        c.create_oval(cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer,
                      outline=ring_col, width=1.5, tags="core")

        # 4. Segmented rotating orbital arcs
        n_arcs = 3
        for i in range(n_arcs):
            start_a = self._ring_angle + i * (360 / n_arcs)
            extent = 45 + 15 * math.sin(self._phase + i)
            r_arc = int(r + self._RING_GAP * (1.5 + 0.3 * i))
            c.create_arc(cx - r_arc, cy - r_arc, cx + r_arc, cy + r_arc,
                         start=start_a, extent=extent,
                         outline=ring_col, width=2, style="arc", tags="core")

        # Counter-rotating arc during thinking or speaking
        if st in ("THINKING", "SPEAKING"):
            r_think = int(r + self._RING_GAP * 2.5)
            c.create_arc(cx - r_think, cy - r_think, cx + r_think, cy + r_think,
                         start=-self._ring_angle * 1.5, extent=80,
                         outline=_C["cyan_glow"], width=1.5, style="arc", tags="core")

        # 5. Inner core circle
        inner = int(r * 0.62)
        c.create_oval(cx - inner, cy - inner, cx + inner, cy + inner,
                      outline=core_col, fill=_C["bg"], width=2, tags="core")

        # 6. Center glowing reactor dot & halo
        dot = int(r * 0.20)
        brightness = 0.5 + 0.5 * math.sin(self._phase * 3)
        dot_col = self._lerp_colour(_C["bg"], core_col, brightness)
        # Halo ring
        halo = int(dot * 1.5)
        c.create_oval(cx - halo, cy - halo, cx + halo, cy + halo,
                      outline=self._lerp_colour(_C["bg"], core_col, 0.35), width=1, tags="core")
        # Center solid reactor dot
        c.create_oval(cx - dot, cy - dot, cx + dot, cy + dot,
                      fill=dot_col, outline="", tags="core")

        # 7. Radiating spokes
        n_lines = 8
        for i in range(n_lines):
            angle = math.radians(i * (360 / n_lines) + self._ring_angle * 0.25)
            x1 = cx + math.cos(angle) * inner
            y1 = cy + math.sin(angle) * inner
            x2 = cx + math.cos(angle) * r * 0.95
            y2 = cy + math.sin(angle) * r * 0.95
            c.create_line(x1, y1, x2, y2, fill=ring_col, width=1, tags="core")

        # 8. Title above core with letter spacing and tech crosshairs
        c.create_text(cx, max(22, cy - r - self._RING_GAP * 4.6),
                      text="— J · A · R · V · I · S —", fill=_C["cyan"],
                      font=self._fn_title, tags="core")

        # 9. State label below core with glow underline
        lbl_y = cy + r + self._RING_GAP * 4.4
        c.create_text(cx, lbl_y, text=label, fill=core_col,
                      font=self._fn_big, tags="core")
        # Cyan accent underline
        c.create_line(cx - 45, lbl_y + 16, cx + 45, lbl_y + 16,
                      fill=core_col, width=1.5, tags="core")

    def _draw_boot_overlay(self, cx: int, cy: int, w: int, h: int) -> None:
        """Render technical, engineering-grade subsystem boot sequence on canvas."""
        c = self._core_canvas
        card_w = min(520, w - 40)
        card_h = min(320, h - 40)
        x1, y1 = cx - card_w // 2, cy - card_h // 2
        x2, y2 = cx + card_w // 2, cy + card_h // 2

        # Outer tech bracket
        c.create_rectangle(x1, y1, x2, y2, outline=_C["panel_edge"], width=1.5, fill=_C["panel_inner"], tags="core")
        for bx, by in ((x1, y1), (x2, y1), (x1, y2), (x2, y2)):
            c.create_text(bx, by, text="┼", fill=_C["cyan"], font=self._fn_small, tags="core")

        # Header
        c.create_text(cx, y1 + 22, text="— J · A · R · V · I · S   //   M A R K   V I I I —",
                      fill=_C["cyan"], font=self._fn_title, tags="core")
        c.create_text(cx, y1 + 42, text="SUBSYSTEM INITIALIZATION & INTEGRITY AUDIT",
                      fill=_C["text_dim"], font=self._fn_small, tags="core")
        c.create_line(x1 + 16, y1 + 54, x2 - 16, y1 + 54, fill=_C["cyan_faint"], width=1, tags="core")

        # 5 Stage rows
        stages = [
            ("CONFIG & LOGS", "Config & Logs"),
            ("HARDWARE TELEMETRY", "Hardware Sensors"),
            ("MODEL ROUTER & HEALTH", "Ollama & Dual Models"),
            ("AUDIO / STT / TTS", "Audio Pipeline & Speech"),
            ("TOOLS, PLUGINS & SKILLS", "Tools, Plugins & Skills"),
        ]

        row_y = y1 + 76
        ready_count = 0
        for i, (stage_key, display_title) in enumerate(stages):
            info = self._boot_stages.get(stage_key, {})
            status = info.get("status", "PENDING")
            detail = info.get("detail", "Pending inspection...")
            ms = info.get("elapsed_ms", 0.0)

            if status == "READY":
                badge = "[ READY ]"
                badge_col = _C["green"]
                ready_count += 1
            elif status == "INITIALIZING":
                badge = "[ PROBING ]"
                brightness = 0.5 + 0.5 * math.sin(self._phase * 5.0)
                badge_col = self._lerp_colour(_C["cyan_dim"], _C["cyan"], brightness)
            elif status == "DEGRADED":
                badge = "[ DEGRADED ]"
                badge_col = _C["amber"]
                ready_count += 1
            elif status == "FAILED":
                badge = "[ FAILED ]"
                badge_col = _C["red"]
            else:
                badge = "[ PENDING ]"
                badge_col = _C["cyan_dim"]

            ms_str = f"({int(ms)}ms)" if ms > 0 else ""
            c.create_text(x1 + 24, row_y, text=f"[{i+1}/5] {display_title}",
                          anchor="w", fill=_C["text"], font=self._fn_label, tags="core")
            c.create_text(x1 + 240, row_y, text=badge,
                          anchor="w", fill=badge_col, font=self._fn_value, tags="core")
            detail_trunc = (detail[:26] + "…") if len(detail) > 26 else detail
            c.create_text(x2 - 24, row_y, text=f"{detail_trunc} {ms_str}",
                          anchor="e", fill=_C["text_dim"], font=self._fn_small, tags="core")
            row_y += 28

        # Progress bar
        bar_w = card_w - 60
        bar_x1 = cx - bar_w // 2
        bar_x2 = cx + bar_w // 2
        bar_y1 = y2 - 46
        bar_y2 = y2 - 36
        prog_frac = ready_count / len(stages)
        c.create_rectangle(bar_x1, bar_y1, bar_x2, bar_y2, outline=_C["panel_edge"], fill=_C["bg"], width=1, tags="core")
        if prog_frac > 0:
            fill_x2 = bar_x1 + int(bar_w * prog_frac)
            c.create_rectangle(bar_x1 + 1, bar_y1 + 1, fill_x2 - 1, bar_y2 - 1, outline="", fill=_C["cyan"], tags="core")

        pct_text = "SYSTEM 100% OPERATIONAL — ENTERING HUD" if prog_frac >= 1.0 else f"BOOT PROGRESS: {int(prog_frac * 100)}%"
        c.create_text(cx, y2 - 20, text=pct_text, fill=_C["cyan_dim"] if prog_frac < 1.0 else _C["green"],
                      font=self._fn_small, tags="core")

    # ── Waveform drawing (dual-symmetrical oscilloscope) ────────────────
    def _draw_waveform(self) -> None:
        c = self._wave_canvas
        c.delete("wave")
        w = c.winfo_width()
        h = c.winfo_height()
        if w < 10:
            return

        st = self.status.get()
        amp = (3.5 + 14.0 * self._wave_energy)
        if st == "LISTENING":
            amp += 36.0 * getattr(self, "_mic_level_smoothed", 0.0)
        if self.reduced_motion:
            amp = 2.0

        col = _C["cyan"] if st in {"LISTENING", "SPEAKING"} else (
              _C["amber"] if st == "ACTING" else _C["cyan_dim"])

        mid = h / 2
        pts: list[float] = []
        for i in range(self._WAVE_PTS):
            x = i * (w / (self._WAVE_PTS - 1))
            envelope = math.exp(-((i / self._WAVE_PTS - 0.5) * 3.0) ** 2)
            y = mid + math.sin(i * 0.16 + self._phase * 3.2) * amp * envelope
            if st == "SPEAKING" and not self.reduced_motion:
                y += math.sin(i * 0.45 + self._phase * 5.5) * amp * 0.35 * envelope
            pts.extend((x, y))

        if len(pts) >= 4:
            # Main wave
            c.create_line(*pts, fill=col, width=1.5, smooth=True, tags="wave")
            # Symmetrical reflected wave
            mirror: list[float] = []
            for j in range(0, len(pts), 2):
                mirror.extend((pts[j], 2 * mid - (pts[j + 1] - mid)))
            c.create_line(*mirror, fill=self._lerp_colour(_C["bg"], col, 0.30),
                          width=1, smooth=True, tags="wave")

        # Center axis hairline
        c.create_line(0, mid, w, mid, fill=_C["cyan_faint"], width=1, tags="wave")

        # Speaking indicator icon
        if st == "SPEAKING":
            c.create_text(w - 24, mid, text="🔊", font=self._fn_label, fill=_C["cyan"], tags="wave")

    # ── Log management ──────────────────────────────────────────────────
    def _append_log(self, text: str) -> None:
        self._log_lines.append(text)
        if len(self._log_lines) > self._LOG_MAX:
            self._log_lines = self._log_lines[-self._LOG_MAX:]
        self._log_text.configure(state="normal")
        self._log_text.insert(tk.END, text + "\n")
        self._log_text.see(tk.END)
        self._log_text.configure(state="disabled")

    def _refresh_actions(self) -> None:
        self._actions_text.configure(state="normal")
        self._actions_text.delete("1.0", tk.END)
        if not self._actions:
            self._actions_text.insert(tk.END, "Awaiting voice or keyboard instruction…\n")
        else:
            for ts, stage, detail in self._actions[-14:]:
                self._actions_text.insert(tk.END, f"{ts} [{stage}] {detail[:60]}\n")
        self._actions_text.see(tk.END)
        self._actions_text.configure(state="disabled")

    # ── Colour utilities ────────────────────────────────────────────────
    @staticmethod
    def _lerp_colour(c1: str, c2: str, t: float) -> str:
        r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
        r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
        r = int(r1 + (r2 - r1) * t)
        g = int(g1 + (g2 - g1) * t)
        b = int(b1 + (b2 - b1) * t)
        return f"#{r:02x}{g:02x}{b:02x}"

    # ────────────────────────────────────────────────────────────────────
    # Backward compatibility shim
    # ────────────────────────────────────────────────────────────────────
    @property
    def feed(self) -> tk.Text:
        return self._log_text

    def run(self) -> None:
        self.root.mainloop()
