"""Low-latency Tkinter HUD with telemetry feed and animated arc-core waveform."""
from __future__ import annotations

import math
import queue
import tkinter as tk
from tkinter import scrolledtext
from typing import Callable


class JarvisHUD:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("J.A.R.V.I.S. // LOCAL GUI ASSISTANT")
        self.root.configure(bg="#07111d")
        self.root.geometry("700x520")
        self.status = tk.StringVar(value="IDLE")
        self.context = tk.StringVar(value="Active window: scanning...")
        self.privacy = tk.StringVar(value="MICROPHONE: OFF")
        self.hw_telemetry = tk.StringVar(value="CPU: … | RAM: … | GPU: …")
        tk.Label(self.root, text="J.A.R.V.I.S.", fg="#53e6ff", bg="#07111d", font=("Segoe UI", 24, "bold")).pack(pady=(14, 0))
        tk.Label(self.root, textvariable=self.status, fg="#ffbc4b", bg="#07111d", font=("Consolas", 14, "bold")).pack()
        self.canvas = tk.Canvas(self.root, width=500, height=100, bg="#07111d", highlightthickness=0)
        self.canvas.pack(pady=8)
        tk.Label(self.root, textvariable=self.context, fg="#a9c7d7", bg="#07111d").pack()
        self._lbl_hw = tk.Label(self.root, textvariable=self.hw_telemetry, fg="#53e6ff", bg="#07111d", font=("Consolas", 9))
        self._lbl_hw.pack(pady=(2, 2))
        tk.Label(self.root, textvariable=self.privacy, fg="#ff7b72", bg="#07111d", font=("Consolas", 9, "bold")).pack(pady=(2, 4))
        self.feed = scrolledtext.ScrolledText(self.root, height=14, bg="#0c1b2a", fg="#c6edf5", insertbackground="white", relief="flat")
        self.feed.pack(fill="both", expand=True, padx=18, pady=(8, 18))
        self.feed.configure(state="disabled")
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()
        self._phase = 0.0
        self._on_text: Callable[[str], None] | None = None
        self._on_voice_toggle: Callable[[], None] | None = None
        self._on_sandbox_toggle: Callable[[], None] | None = None
        self._on_model_switch: Callable[[str, str | None], None] | None = None
        self.sandbox_enabled = tk.BooleanVar(value=True)
        self.ai_status = tk.StringVar(value="AI: AUTO")

        self._btn_frame = tk.Frame(self.root, bg="#07111d")
        self._btn_frame.pack(pady=(0, 8))

        self.voice_button = tk.Button(self._btn_frame, text="VOICE: OFF", command=self._toggle_voice, bg="#153c52", fg="#53e6ff", relief="flat")
        self.voice_button.pack(side="left", padx=4)

        self.sandbox_button = tk.Button(self._btn_frame, text="SANDBOX: ON", command=self._toggle_sandbox, bg="#102e3d", fg="#53e6ff", relief="flat")
        self.sandbox_button.pack(side="left", padx=4)

        self.entry = tk.Entry(self.root, bg="#102a3d", fg="white", insertbackground="white")
        self.entry.pack(fill="x", padx=18, pady=(0, 14))
        self.entry.bind("<Return>", self._submit_text)
        self.root.after(40, self._tick)

    def set_text_handler(self, callback: Callable[[str], None]) -> None:
        self._on_text = callback

    def set_voice_handler(self, callback: Callable[[], None]) -> None:
        self._on_voice_toggle = callback

    def set_stop_handler(self, callback: Callable[[], None]) -> None:
        self._on_stop = callback

    def set_sandbox_handler(self, callback: Callable[[], None]) -> None:
        self._on_sandbox_toggle = callback

    def set_model_switch_handler(self, callback: Callable[[str, str | None], None]) -> None:
        self._on_model_switch = callback

    def set_privacy_handlers(self, **_kwargs: object) -> None:
        pass

    def ask_cloud_consent(self, req: object) -> object:
        from core.security.cloud_consent import CloudConsentResponse
        reason = getattr(req, "reason", str(req))
        return CloudConsentResponse("allow_once" if self.confirm(reason) else "deny_local")

    def post_ai_status(self, status_tag: str, model_name: str, provider: str, detail: str = "") -> None:
        self.events.put(("status_ai", f"{status_tag}: {model_name} ({provider})"))

    def update_model_choices(self, local_models: list[str], cloud_models: list[str], current_mode: str, current_model: str = "") -> None:
        self.events.put(("status_ai", f"{current_mode}: {current_model or 'auto'}"))

    def set_sandbox_enabled(self, enabled: bool) -> None:
        self.events.put(("sandbox", "1" if enabled else "0"))

    def _toggle_sandbox(self) -> None:
        if self._on_sandbox_toggle:
            self._on_sandbox_toggle()
        else:
            cur = self.sandbox_enabled.get()
            self.set_sandbox_enabled(not cur)

    def set_voice_enabled(self, enabled: bool) -> None:
        self.voice_button.configure(text="VOICE: ON (say 'Jarvis, …')" if enabled else "VOICE: OFF")
        self.privacy.set("MICROPHONE: ACTIVE — wake-word listening" if enabled else "MICROPHONE: OFF")

    def _toggle_voice(self) -> None:
        if self._on_voice_toggle:
            self._on_voice_toggle()

    def _submit_text(self, _event: object) -> None:
        text = self.entry.get().strip()
        if text and self._on_text:
            self.entry.delete(0, tk.END)
            self._on_text(text)

    def post_status(self, status: str) -> None:
        self.events.put(("status", status))

    def post_log(self, message: str) -> None:
        self.events.put(("log", message))

    def post_timeline(self, stage: str, detail: str) -> None:
        self.events.put(("log", f"[{stage.upper()}] {detail}"))

    def post_context(self, context: str) -> None:
        self.events.put(("context", context))

    def post_boot_stage(self, stage_info: object) -> None:
        msg = f"[BOOT] {stage_info}" if not hasattr(stage_info, 'detail') else f"[BOOT] {stage_info.stage.value}: {stage_info.status.value} - {stage_info.detail}"
        self.events.put(("log", msg))

    def post_boot_complete(self) -> None:
        self.events.put(("log", "[BOOT] All subsystems ready. Active HUD unlocked."))

    def set_reduced_motion(self, reduced: bool) -> None:
        self.reduced_motion = bool(reduced)

    def confirm(self, prompt: str) -> bool:
        from tkinter import messagebox
        return messagebox.askyesno("J.A.R.V.I.S. confirmation required", prompt, parent=self.root)

    def _tick(self) -> None:
        while not self.events.empty():
            kind, value = self.events.get_nowait()
            if kind == "status": self.status.set(value)
            elif kind == "context": self.context.set(value)
            elif kind == "status_ai": self.ai_status.set(value)
            elif kind == "sandbox":
                is_on = (value == "1")
                self.sandbox_enabled.set(is_on)
                self.sandbox_button.configure(
                    text="SANDBOX: ON" if is_on else "SANDBOX: OFF",
                    fg="#53e6ff" if is_on else "#ffb300",
                    bg="#102e3d" if is_on else "#381c00",
                )
            else:
                self.feed.configure(state="normal"); self.feed.insert(tk.END, value + "\n"); self.feed.see(tk.END); self.feed.configure(state="disabled")
        self._phase += 0.18
        self.canvas.delete("wave")
        active = self.status.get() in {"LISTENING", "SPEAKING", "THINKING", "ACTING"}
        amp = 27 if active else 7
        points = []
        for x in range(0, 500, 4):
            y = 50 + math.sin(x / 19 + self._phase) * amp * math.exp(-((x - 250) / 170) ** 2)
            points.extend((x, y))
        self.canvas.create_line(*points, fill="#53e6ff", width=2, tags="wave", smooth=True)

        self._hw_tick = getattr(self, "_hw_tick", 0) + 1
        if self._hw_tick % 25 == 0:
            try:
                from core.hardware_monitor import get_hardware_monitor
                s = get_hardware_monitor().format_hud_summary()
                gpu_p = s.get("GPU_NAME", "GPU") + ": " + s.get("GPU_VAL", "")
                self.hw_telemetry.set(f"CPU: {s.get('CPU_VAL', '')} | RAM: {s.get('RAM_VAL', '')} | {gpu_p}")
            except Exception:
                pass

        self.root.after(40, self._tick)

    def run(self) -> None:
        self.root.mainloop()
