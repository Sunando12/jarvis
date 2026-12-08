"""Threaded J.A.R.V.I.S. orchestrator for local Qwen planning and GUI-only tools."""
from __future__ import annotations

import threading
import importlib.util
import json
import sys
import time
from datetime import datetime
from typing import Any, Dict, List

from audio_io import AudioIO
from config import SETTINGS
from gui_controller import GUIController, ActionResult
from llm_brain import OllamaBrain
from intent_router import IntentRouter
from memory_store import LocalMemory

# Modular upgrades
from logging_setup import setup_logging, get_logger
from modes import ModeManager
from tools.registry import get_tool_registry
from router.model_router import get_model_router
from emotion.tone_detector import ToneDetector
from emotion.persona_adapter import PersonaAdapter
from watchdog import AssistantWatchdog
from core.planner import TaskPlanner
from core.grounding import GroundingVerifier
from core.telemetry import StageProfiler

# Theme-aware HUD selection: "modern" dashboard or "classic" compact HUD.
if SETTINGS.hud_theme == "modern":
    from hud_modern import JarvisHUD
else:
    from hud_ui import JarvisHUD


class Jarvis:
    def __init__(self, hud: Optional[Any] = None) -> None:
        if hud is not None:
            self.hud = hud
        elif SETTINGS.hud_theme == "modern":
            from hud_modern import JarvisHUD
            self.hud = JarvisHUD()
        else:
            from hud_ui import JarvisHUD
            self.hud = JarvisHUD()
        self.logger = setup_logging(log_file=SETTINGS.log_file, hud_callback=self.hud.post_log)
        self.audio = AudioIO(
            self.hud.post_status,
            self.hud.post_log,
            on_rms=getattr(self.hud, "post_mic_level", None),
        )
        self.gui = GUIController(self.hud.post_log, self._confirm_action)
        self.brain = OllamaBrain()
        self.memory = LocalMemory(SETTINGS.memory_database)
        self.router = IntentRouter()
        self.modes = ModeManager(initial_mode=SETTINGS.active_mode)
        self.tool_registry = get_tool_registry()
        self.model_router = get_model_router()
        self.tone_detector = ToneDetector()
        self.persona_adapter = PersonaAdapter()
        self.planner = TaskPlanner()
        self.grounding = GroundingVerifier()
        self.telemetry = StageProfiler(
            log_file=getattr(SETTINGS, "telemetry_file", "logs/telemetry.jsonl"),
            logger=self.logger,
        )
        self.watchdog = AssistantWatchdog(
            logger=self.logger,
            on_hang_detected=self.abort,
            max_processing_seconds=getattr(SETTINGS, "request_timeout_s", 180.0) + 10.0,
        )
        self._processing = threading.Lock()
        self._abort_event = threading.Event()

        # Background Hardware Telemetry Engine (Intel Core i7-13620H + 24GB DDR5 + RTX 5050)
        try:
            from core.hardware_monitor import get_hardware_monitor
            self.hardware_monitor = get_hardware_monitor()
            self.hardware_monitor.start()
        except Exception as exc:
            self.hardware_monitor = None
            self.logger.warning(f"Could not initialize HardwareMonitor: {exc}")

        # Background Model Health Tracker Engine
        try:
            from core.model_health import get_model_health_tracker
            self.model_health_tracker = get_model_health_tracker()
            self.model_health_tracker.start()
        except Exception as exc:
            self.model_health_tracker = None
            self.logger.warning(f"Could not initialize ModelHealthTracker: {exc}")

        # Sandbox mode initialization (persisted in SQLite preferences)
        saved_sandbox = self.memory.get_preference("sandbox_mode")
        if saved_sandbox is not None:
            self.sandbox_mode = (saved_sandbox.lower() in {"1", "true", "on"})
        else:
            self.sandbox_mode = getattr(SETTINGS, "sandbox_mode", True)
        self.gui.set_sandbox_mode(self.sandbox_mode)

        self.hud.set_text_handler(self.submit)
        self.hud.set_voice_handler(self.toggle_voice)
        if hasattr(self.hud, "set_stop_handler"):
            self.hud.set_stop_handler(self.abort)
        if hasattr(self.hud, "set_sandbox_handler"):
            self.hud.set_sandbox_handler(self.toggle_sandbox)
        if hasattr(self.hud, "set_sandbox_enabled"):
            self.hud.set_sandbox_enabled(self.sandbox_mode)
        if hasattr(self.hud, "post_mode"):
            self.hud.post_mode(self.modes.current_mode)
        self._voice_stop = threading.Event()
        self._voice_active = False
        # Plugin Manager initialization & dynamic skill/tool discovery
        try:
            from plugins.loader import get_plugin_manager
            self.plugin_manager = get_plugin_manager(
                plugins_dir=Path(__file__).resolve().parent / "plugins",
                log_callback=self.hud.post_log,
                hud_notify=self.hud.post_timeline,
                speak_callback=self.audio.speak,
            )
            plugin_count = self.plugin_manager.discover_and_load(
                tool_registry=self.tool_registry,
                gui_controller=self.gui,
                intent_router=self.router,
            )
            self.logger.info(f"Loaded {plugin_count} dynamic plugin(s) from plugins/ directory.")
        except Exception as exc:
            self.plugin_manager = None
            self.logger.warning(f"Plugin discovery error: {exc}")

        self._install_hotkeys()

        # Real Subsystem Boot Sequence Coordinator
        try:
            from core.boot_sequence import BootSequenceManager
            self.boot_manager = BootSequenceManager(
                on_stage_update=getattr(self.hud, "post_boot_stage", None),
                on_complete=self._on_boot_complete,
                stage_timeout_s=getattr(SETTINGS, "boot_timeout_s", 2.5),
            )
        except Exception as exc:
            self.boot_manager = None
            self.logger.warning(f"Could not initialize BootSequenceManager: {exc}")

        self.logger.info("J.A.R.V.I.S. core initialization complete.")

    def _on_boot_complete(self, stages: list[Any], success: bool) -> None:
        """Called when the async boot sequence finishes all subsystem probes."""
        self.logger.info(f"Subsystem boot sequence complete (success={success}).")
        if hasattr(self.hud, "post_boot_complete"):
            try:
                self.hud.post_boot_complete()
            except Exception:
                pass
        try:
            detected_model = self.brain.detect_model()
            if hasattr(self.hud, "post_model"):
                self.hud.post_model(detected_model)
        except Exception:
            pass
        # Handover smoothly to startup salute
        if hasattr(self.hud, "root"):
            self.hud.root.after(350, self.trigger_startup_salute)
        else:
            self.trigger_startup_salute()

    def shutdown(self) -> None:
        """Cleanly shut down all background telemetry engines, monitors, and speech threads."""
        if hasattr(self, "hardware_monitor") and self.hardware_monitor:
            try:
                self.hardware_monitor.stop()
            except Exception:
                pass
        if hasattr(self, "model_health_tracker") and self.model_health_tracker:
            try:
                self.model_health_tracker.stop()
            except Exception:
                pass
        if hasattr(self, "audio") and hasattr(self.audio, "_tts"):
            try:
                self.audio._tts.shutdown()
            except Exception:
                pass

    def toggle_sandbox(self, explicit_state: Optional[bool] = None) -> None:
        """Toggle or set Sandbox mode, update UI, persist to memory, and log."""
        if explicit_state is not None:
            self.sandbox_mode = bool(explicit_state)
        else:
            self.sandbox_mode = not self.sandbox_mode

        self.gui.set_sandbox_mode(self.sandbox_mode)
        if hasattr(self.hud, "set_sandbox_enabled"):
            self.hud.set_sandbox_enabled(self.sandbox_mode)
        if hasattr(self.hud, "post_mode"):
            self.hud.post_mode(self.modes.current_mode)

        status_str = "ON (Guardrails active)" if self.sandbox_mode else "OFF (Unrestricted execution)"
        self.memory.set_preference("sandbox_mode", "on" if self.sandbox_mode else "off")
        self.logger.info(f"Sandbox mode switched: {status_str}")
        self.hud.post_log(f"Sandbox mode: {status_str}")
        self.hud.post_timeline("sandbox", f"Mode set to {status_str}")
        self.audio.speak(f"Sandbox mode {'enabled. Safety guardrails are active.' if self.sandbox_mode else 'disabled. Direct execution unlocked.'}")

    def _install_hotkeys(self) -> None:
        try:
            import keyboard
            keyboard.add_hotkey("esc", self.abort)
            keyboard.add_hotkey("ctrl+alt+m", lambda: self.hud.post_log("Muted." if self.audio.toggle_mute() else "Audio restored."))
            keyboard.add_hotkey("ctrl+alt+j", self.listen)
            keyboard.add_hotkey(getattr(SETTINGS, "briefing_hotkey", "ctrl+alt+b"), lambda: self.session_briefing())
            keyboard.add_hotkey(getattr(SETTINGS, "focus_hotkey", "ctrl+alt+f"), lambda: self.toggle_dnd_routine())
        except Exception as exc:
            self.hud.post_log(f"Global hotkeys unavailable ({exc}); use the VOICE button or HUD text input.")

    def session_briefing(self) -> str:
        """Deliver a concise, time-aware briefing covering hardware, power, mode, and pending items."""
        hour = datetime.now().hour
        title = getattr(SETTINGS, "user_title", "Sir")
        if 5 <= hour < 12:
            time_greeting = f"Good morning, {title}."
        elif 12 <= hour < 17:
            time_greeting = f"Good afternoon, {title}."
        else:
            time_greeting = f"Good evening, {title}."

        parts = [time_greeting]

        # Mode and Sandbox status
        mode_str = self.modes.current_mode.upper()
        sb_str = "guarded" if self.sandbox_mode else "unrestricted"
        parts.append(f"Operating in {mode_str} mode with sandbox {sb_str}.")

        # Hardware & power status
        try:
            from core.hardware_monitor import get_hardware_monitor
            snap = get_hardware_monitor().get_latest_snapshot()
            if snap.system.battery_percent is not None:
                power_status = "on AC power" if snap.system.power_plugged else "on battery"
                parts.append(f"System is {power_status} at {snap.system.battery_percent:.0f}%.")
            if snap.gpu.is_nvidia and snap.gpu.temp_c is not None:
                parts.append(f"RTX 5050 GPU running at {int(snap.gpu.temp_c)}°C.")
        except Exception:
            pass

        # Notes count
        try:
            from plugins.loader import get_plugin_manager
            pm = get_plugin_manager()
            prod_plugin = pm.get_plugin("ProductivityPlugin")
            if prod_plugin and hasattr(prod_plugin, "_notes"):
                note_cnt = len(prod_plugin._notes)
                if note_cnt > 0:
                    parts.append(f"You have {note_cnt} active quick note{'s' if note_cnt > 1 else ''}.")
        except Exception:
            pass

        briefing_text = " ".join(parts)
        self.hud.post_timeline("briefing", briefing_text)
        self.hud.post_log(f"[BRIEFING] {briefing_text}")
        self.audio.speak(briefing_text)
        return briefing_text

    def toggle_dnd_routine(self) -> None:
        """Toggle Do-Not-Disturb and focus mode."""
        if self.modes.current_mode == "focus":
            self.modes.set_mode("default")
            msg = "Focus mode deactivated. Normal notifications restored."
        else:
            self.modes.set_mode("focus")
            msg = "Focus mode engaged. Notifications and distractions muted."
        self.hud.post_timeline("focus", msg)
        self.hud.post_log(msg)
        self.audio.speak(msg)

    def trigger_startup_salute(self) -> None:
        """Trigger a non-blocking, time-aware startup salute respecting configuration and cancellation."""
        if not getattr(SETTINGS, "startup_salute_enabled", True):
            return
        if getattr(self, "_salute_fired", False):
            return
        self._salute_fired = True

        hour = datetime.now().hour
        if 5 <= hour < 12:
            time_greeting = "Good morning"
        elif 12 <= hour < 17:
            time_greeting = "Good afternoon"
        else:
            time_greeting = "Good evening"

        salute = f"{time_greeting}, Boss. J.A.R.V.I.S. is online. All core systems standing by."
        self.logger.info(f"Startup salute triggered: '{salute}'")
        self.hud.post_timeline("salute", salute)
        self.audio.speak(salute)

    def abort(self) -> None:
        """Immediately abort active generation, tool execution, and speech playback."""
        self._abort_event.set()
        self.gui.abort()
        self.audio.interrupt()
        self.hud.post_log("Execution interrupted by user.")
        self.hud.post_timeline("stopped", "Interrupted by user.")
        self.hud.post_status("IDLE")

    def toggle_voice(self) -> None:
        if self._voice_active:
            self._voice_stop.set()
            self._voice_active = False
            self.hud.set_voice_enabled(False)
            if hasattr(self.hud, "post_mic_info"):
                self.hud.post_mic_info("OFF")
            self.hud.post_status("IDLE")
            self.hud.post_log("Wake-word listening paused.")
            return
        self._voice_stop = threading.Event()
        self._voice_active = True
        self.hud.set_voice_enabled(True)
        if hasattr(self.hud, "post_mic_info"):
            try:
                dev = self.audio.get_active_device_info()
                self.hud.post_mic_info(f"{dev.name[:14]} (16k)")
            except Exception:
                self.hud.post_mic_info("ACTIVE")
        self.hud.post_log("Wake-word listening enabled. Say: Jarvis, open YouTube in Chrome.")
        threading.Thread(target=self._voice_supervisor, daemon=True).start()

    def _voice_supervisor(self) -> None:
        """Keep wake-word listening available across transient microphone/service startup failures."""
        while self._voice_active and not self._voice_stop.is_set():
            self.audio.listen_continuously(self.submit, self._voice_stop)
            if self._voice_stop.is_set():
                break
            self.hud.post_log("Voice listener paused unexpectedly; retrying in two seconds.")
            self._voice_stop.wait(5)

    def _confirm_action(self, prompt: str) -> bool:
        """Announce a risky operation before presenting the modal visual consent control.
        If Sandbox mode is OFF, confirmation is auto-approved with an audit log.
        """
        if not self.sandbox_mode:
            self.logger.info(f"Sandbox OFF: Auto-approving action for prompt: '{prompt}'")
            self.hud.post_log(f"Sandbox OFF: Auto-approved '{prompt}'")
            return True

        self.hud.post_status("CONFIRMATION REQUIRED")
        self.hud.post_log("Confirmation required: " + prompt)
        self.audio.speak("Confirmation required. " + prompt)
        approved = self.hud.confirm(prompt)
        self.hud.post_log("Action approved." if approved else "Action declined.")
        self.hud.post_status("ACTING" if approved else "IDLE")
        return approved

    def listen(self) -> None:
        threading.Thread(target=lambda: self._voice_worker(), daemon=True).start()

    def _voice_worker(self) -> None:
        phrase = self.audio.listen_once()
        if phrase:
            self.hud.post_timeline("heard", phrase)
            self._run(phrase)

    def submit(self, text: str) -> None:
        # Barge-in: if JARVIS is currently speaking, new input immediately halts speech
        if hasattr(self.audio, "is_speaking") and self.audio.is_speaking():
            self.audio.interrupt()
        self.hud.post_timeline("heard", text)
        threading.Thread(target=lambda: self._run(text), daemon=True).start()

    def _run(self, text: str) -> None:
        if not self._processing.acquire(blocking=False):
            self.hud.post_log("Already processing a request. Please wait a moment.")
            return
        self._abort_event.clear()
        self.gui.reset_abort()
        self.audio.set_command_busy(True)
        self.watchdog.notify_start(text)
        profiler = StageProfiler(
            log_file=getattr(SETTINGS, "telemetry_file", "logs/telemetry.jsonl"),
            logger=self.logger,
        )
        try:
            self.memory.record("command", text)
            self.memory.add_chat_turn("user", text)

            # Affect and tone calibration
            tone_state = self.tone_detector.detect(
                text=text,
                current_mode=self.modes.current_mode,
                recent_history=self.memory.get_recent_chat_turns(3),
            )
            self.audio.set_tone_pacing(tone_state.tone)
            self.memory.set_session_tone(tone_state.tone)
            self.logger.info(f"Affect detection: tone={tone_state.tone}, cues={tone_state.cues}")

            with profiler.measure("routing"):
                intent = self.router.route(text)
            self.hud.post_timeline("intent", f"{intent.name} — confidence {intent.confidence:.0%}")

            # Complex multi-step reasoning plan-before-act check
            if self.planner.is_complex_request(text) and intent.name not in (
                "greeting", "status_query", "tell_time", "mute_toggle",
                "identity_query", "switch_mode", "query_mode",
            ):
                with profiler.measure("planning"):
                    plan = self.planner.create_plan(text)
                if plan and plan.is_multi_step:
                    self.hud.post_timeline("plan", f"Plan: {plan.summary} ({len(plan.steps)} steps)")
                    self.logger.info(f"Decomposed task plan: {plan.steps}")

            # ── Mode switching & querying ─────────────────────────────────
            if intent.name == "switch_mode":
                target_mode = str(intent.arguments.get("mode", "default")) if intent.arguments else "default"
                if self.modes.set_mode(target_mode):
                    cfg = self.modes.get_config()
                    ans = f"Switched to {cfg.name.upper()} mode. {cfg.description}"
                    if hasattr(self.hud, "post_model"):
                        self.hud.post_model(f"[{cfg.name.upper()}]")
                    if hasattr(self.hud, "post_mode"):
                        self.hud.post_mode(cfg.name)
                else:
                    ans = f"Mode '{target_mode}' not recognized. Available modes: {', '.join(self.modes.available_modes())}."
                self.hud.post_timeline("mode", ans)
                self.audio.speak(ans)
                return
            if intent.name == "query_mode":
                cfg = self.modes.get_config()
                ans = f"Currently in {cfg.name.upper()} mode: {cfg.description}"
                self.hud.post_timeline("mode", ans)
                self.audio.speak(ans)
                return

            # ── Sandbox mode toggles & querying ─────────────────────────────
            if intent.name == "set_sandbox":
                req_state = bool(intent.arguments.get("enabled", True)) if intent.arguments else True
                self.toggle_sandbox(explicit_state=req_state)
                return
            if intent.name == "toggle_sandbox":
                self.toggle_sandbox()
                return
            if intent.name == "query_sandbox":
                st = "ON (Guardrails active)" if self.sandbox_mode else "OFF (Unrestricted execution)"
                ans = f"Sandbox mode is currently {st}."
                self.hud.post_timeline("sandbox", ans)
                self.audio.speak(ans)
                return

            # ── Voice Lock mode toggles & querying ─────────────────────────
            if intent.name in {"set_voice_lock", "toggle_voice_lock", "query_voice_lock"}:
                try:
                    from voice.speaker_verification import get_speaker_verifier
                    verifier = get_speaker_verifier()
                    if intent.name == "set_voice_lock":
                        target_state = bool(intent.arguments.get("enabled", True)) if intent.arguments else True
                        verifier.set_enabled(target_state)
                    elif intent.name == "toggle_voice_lock":
                        verifier.set_enabled(not verifier.enabled)
                    st_vl = "ENABLED (Biometric gating active)" if verifier.enabled else "DISABLED (Open access)"
                    ans_vl = f"Voice Lock is {st_vl}."
                    self.hud.post_timeline("voice_lock", ans_vl)
                    self.audio.speak(f"Voice Lock {'enabled' if verifier.enabled else 'disabled'}.")
                except Exception as vl_err:
                    self.hud.post_log(f"Voice lock error: {vl_err}")
                return

            if intent.name == "session_briefing":
                self.session_briefing()
                return

            # ── Conversational intents (no tool call) ───────────────────
            if intent.name == "greeting":
                answer = "Hello, sir. J.A.R.V.I.S. is online and at your service."
                self.hud.post_timeline("complete", answer)
                self.audio.speak(answer)
                return
            if intent.name == "status_query":
                answer = "All systems are operational and running within normal parameters, sir."
                self.hud.post_timeline("complete", answer)
                self.audio.speak(answer)
                return
            if intent.name == "identity_query":
                answer = "I am J.A.R.V.I.S., your local Windows desktop assistant."
                self.hud.post_timeline("complete", answer)
                self.audio.speak(answer)
                return
            if intent.name == "gratitude":
                answer = "Always a pleasure to be of assistance, sir."
                self.hud.post_timeline("complete", answer)
                self.audio.speak(answer)
                return
            if intent.name == "tell_time":
                now = datetime.now()
                answer = f"It's {now.strftime('%I:%M %p')} on {now.strftime('%A, %B %d, %Y')}."
                self.hud.post_timeline("complete", answer)
                self.audio.speak(answer)
                return
            if intent.name == "mute_toggle":
                muted = self.audio.toggle_mute()
                answer = "Audio muted." if muted else "Audio restored."
                self.hud.post_log(answer)
                self.hud.post_timeline("complete", answer)
                self.audio.speak(answer)
                return

            # ── Smart Casual Chat vs. Action Gate ─────────────────────────
            # Stream conversational banter, Q&A, and casual dialogue with instant sentence TTS
            if intent.name == "chat_conversation" or self.modes.current_mode == "chat":
                self.hud.post_status("THINKING")
                installed_models = self.brain.get_installed_models()
                tier, model_to_use = self.model_router.route(
                    text,
                    mode=self.modes.current_mode,
                    installed_models=installed_models,
                )
                self.logger.info(f"Casual Chat route: tier={tier.upper()}, model={model_to_use}, mode={self.modes.current_mode}")
                if hasattr(self.hud, "post_model"):
                    self.hud.post_model(f"{model_to_use} [{self.modes.current_mode.upper()}]")

                episodic_ctx = self.memory.build_episodic_context(text, top_k=3)
                persona_ctx = self.memory.build_persona_context(chat_turn_limit=6)
                user_content_blocks = []
                if episodic_ctx:
                    user_content_blocks.append(episodic_ctx)

                # Context awareness: inject active desktop / clipboard context if user refers to it
                if any(kw in text.lower() for kw in ("this error", "this code", "my screen", "copied", "clipboard", "active window")):
                    try:
                        ctx_res = self.gui.get_active_context()
                        if ctx_res.ok:
                            user_content_blocks.append(f"[Active Desktop Context: {ctx_res.message}]")
                    except Exception:
                        pass

                user_content_blocks.append(f"{persona_ctx}\n\nUser: {text}")

                messages: List[Dict[str, Any]] = [
                    {"role": "user", "content": "\n\n".join(user_content_blocks)}
                ]

                combined_addon = self.persona_adapter.combine_guidance(
                    mode_addon=self.modes.get_config().prompt_addon,
                    tone_state=tone_state,
                )

                full_answer: List[str] = []
                with profiler.measure("tts"):
                    for sentence in self.brain.stream_chat_sentences(
                        messages,
                        model_override=model_to_use,
                        system_prompt_addon=combined_addon,
                        is_casual_chat=True,
                        abort_event=self._abort_event,
                    ):
                        if self._abort_event.is_set():
                            break
                        full_answer.append(sentence)
                        self.hud.post_context(sentence)
                        self.audio.speak_sentence(sentence)

                if self._abort_event.is_set():
                    self.hud.post_timeline("stopped", "Streaming cancelled by user.")
                    return

                final_text = " ".join(full_answer).strip() or "I am at your service, sir."
                self.memory.add_chat_turn("assistant", final_text)
                self.memory.record("outcome", final_text, intent="chat_conversation", ok=True)
                self.hud.post_timeline("complete", final_text)
                self.audio.start_follow_up_window()
                return

            if intent.tool and intent.arguments is not None:
                if self._abort_event.is_set():
                    self.hud.post_timeline("stopped", "Action cancelled by user.")
                    return
                # Mode permission check (enforced only when Sandbox is ON)
                if self.sandbox_mode and not self.modes.is_tool_allowed(intent.tool):
                    blocked_msg = f"Tool '{intent.tool}' is restricted in {self.modes.current_mode.upper()} mode."
                    self.hud.post_log(blocked_msg)
                    self.audio.speak(blocked_msg)
                    return

                # Pydantic schema validation
                valid, validated_args, val_err = self.tool_registry.validate_tool_call(intent.tool, intent.arguments)
                tool_args = validated_args if valid else intent.arguments
                if not valid:
                    self.logger.warning(f"Schema validation warning for {intent.tool}: {val_err}")

                # High-impact confirmation guard (enforced only when Sandbox is ON)
                if self.sandbox_mode and self.tool_registry.is_high_impact(intent.tool):
                    prompt = f"Confirm execution of high-impact action: {intent.tool}({tool_args})"
                    if not self._confirm_action(prompt):
                        declined_msg = f"Action '{intent.tool}' was declined."
                        self.hud.post_timeline("declined", declined_msg)
                        self.audio.speak(declined_msg)
                        return

                self.logger.info(f"Executing tool '{intent.tool}' (Sandbox={'ON' if self.sandbox_mode else 'OFF'}) with args: {tool_args}")
                self.hud.post_status("ACTING")
                self.hud.post_timeline("action", f"{intent.tool}({tool_args})")
                with profiler.measure("tool_exec"):
                    try:
                        result = self.gui.execute(intent.tool, tool_args)
                    except Exception as exec_err:
                        self.logger.exception(f"Action '{intent.tool}' failed: {exec_err}")
                        result = ActionResult(ok=False, message=f"Action '{intent.tool}' failed: {exec_err}", data={})
                inspection = self.gui.inspect_active_ui()
                self.hud.post_context(inspection.data.get("title", inspection.message))

                # Grounding & uncertainty calibration
                with profiler.measure("grounding"):
                    grounding_report = self.grounding.verify_action_response(
                        action_name=intent.tool,
                        action_args=tool_args,
                        action_result={"ok": result.ok, "message": result.message},
                        ui_inspection=inspection.data,
                        proposed_response=result.message,
                    )
                calibrated_message = grounding_report.calibrated_response
                self.memory.record("outcome", calibrated_message, intent=intent.name, ok=result.ok, verification=inspection.data)
                self.hud.post_timeline("verified", calibrated_message)
                self.audio.speak(calibrated_message)
                self.audio.start_follow_up_window()
                return

            self.hud.post_status("THINKING")
            episodic_ctx = self.memory.build_episodic_context(text, top_k=3)
            recent_ctx = "\n".join(f"{record.kind}: {record.text}" for record in self.memory.context())
            context_blocks = []
            if episodic_ctx:
                context_blocks.append(episodic_ctx)
            if recent_ctx:
                context_blocks.append(f"Recent local context (private):\n{recent_ctx}")
            context_blocks.append(f"User request: {text}")
            messages: List[Dict[str, Any]] = [{"role": "user", "content": "\n\n".join(context_blocks)}]
            completed_actions: set[str] = set()

            # Two-tier Ollama routing
            installed_models = self.brain.get_installed_models()
            tier, model_to_use = self.model_router.route(
                text,
                mode=self.modes.current_mode,
                installed_models=installed_models,
            )
            self.logger.info(f"Planner route: tier={tier.upper()}, model={model_to_use}, mode={self.modes.current_mode}")
            if hasattr(self.hud, "post_model"):
                self.hud.post_model(f"{model_to_use} [{self.modes.current_mode.upper()}]")

            for _ in range(SETTINGS.max_agent_rounds):
                if self._abort_event.is_set():
                    self.hud.post_timeline("stopped", "Planning stopped by user.")
                    break
                combined_planner_addon = self.persona_adapter.combine_guidance(
                    mode_addon=self.modes.get_config().prompt_addon,
                    tone_state=tone_state,
                )
                with profiler.measure("planning"):
                    reply = self.brain.chat(
                        messages,
                        model_override=model_to_use,
                        system_prompt_addon=combined_planner_addon,
                        abort_event=self._abort_event,
                    )
                if self._abort_event.is_set():
                    self.hud.post_timeline("stopped", "Planning stopped by user.")
                    break
                messages.append({"role": "assistant", "content": reply.text, "tool_calls": reply.tool_calls})
                if not reply.tool_calls:
                    final = self.brain.clean_spoken_response(reply.text) or "Task complete."
                    with profiler.measure("grounding"):
                        factual_check = self.grounding.verify_factual_claim(
                            claim=final,
                            evidence=[r.text for r in self.memory.context()[-5:]],
                        )
                        final = factual_check.calibrated_response
                    self.memory.add_chat_turn("assistant", final)
                    self.memory.record("outcome", final, intent="llm_planner", ok=True)
                    self.hud.post_timeline("complete", final)
                    self.audio.speak(final)
                    self.audio.start_follow_up_window()
                    break
                for call in reply.tool_calls:
                    if self._abort_event.is_set():
                        self.hud.post_timeline("stopped", "Action stopped by user.")
                        return
                    function = call.get("function", call)
                    name = function.get("name", "")
                    args = function.get("arguments", {})
                    if isinstance(args, str):
                        args = json.loads(args or "{}")

                    # Mode check (enforced only when Sandbox is ON)
                    if self.sandbox_mode and not self.modes.is_tool_allowed(name):
                        msg = f"Tool '{name}' is restricted in {self.modes.current_mode.upper()} mode."
                        self.hud.post_timeline("blocked", msg)
                        self.audio.speak(msg)
                        return

                    # Pydantic schema validation
                    valid, validated_args, val_err = self.tool_registry.validate_tool_call(name, args)
                    if valid:
                        args = validated_args
                    else:
                        self.logger.warning(f"Schema validation fallback for {name}: {val_err}")

                    # High-impact confirmation guard (enforced only when Sandbox is ON)
                    if self.sandbox_mode and self.tool_registry.is_high_impact(name):
                        prompt = f"Confirm execution of high-impact action: {name}({args})"
                        if not self._confirm_action(prompt):
                            msg = f"Action '{name}' was declined by user."
                            self.hud.post_timeline("declined", msg)
                            self.audio.speak(msg)
                            return

                    action_key = f"{name}:{json.dumps(args, sort_keys=True)}"
                    if action_key in completed_actions:
                        message = f"Stopped repeated action: {name} was already completed and verified."
                        self.memory.record("outcome", message, tool=name, ok=True)
                        self.hud.post_timeline("complete", message)
                        self.audio.speak(message)
                        return
                    self.logger.info(f"LLM round tool '{name}' (Sandbox={'ON' if self.sandbox_mode else 'OFF'}) with args: {args}")
                    self.hud.post_status("ACTING"); self.hud.post_timeline("action", f"{name}({args})")
                    with profiler.measure("tool_exec"):
                        try:
                            result = self.gui.execute(name, args)
                        except Exception as exec_err:
                            self.logger.exception(f"LLM tool '{name}' failed: {exec_err}")
                            result = ActionResult(ok=False, message=f"Tool '{name}' failed: {exec_err}", data={})
                    inspection = self.gui.inspect_active_ui()
                    self.hud.post_context(inspection.data.get("title", inspection.message))
                    with profiler.measure("grounding"):
                        grounding_report = self.grounding.verify_action_response(
                            action_name=name,
                            action_args=args,
                            action_result={"ok": result.ok, "message": result.message},
                            ui_inspection=inspection.data,
                            proposed_response=result.message,
                        )
                    calibrated_message = grounding_report.calibrated_response
                    self.memory.record("outcome", calibrated_message, tool=name, ok=result.ok, verification=inspection.data)
                    self.hud.post_timeline("verified", calibrated_message)
                    if result.ok:
                        completed_actions.add(action_key)
                    messages.append({"role": "tool", "tool_name": name, "content": str({"ok": result.ok, "message": calibrated_message, "verification": inspection.data})})
            else:
                self.hud.post_log("Stopped after bounded tool rounds for safety.")
        except Exception as exc:
            message = f"Blocked: {exc}"
            self.memory.record("outcome", message, ok=False)
            self.hud.post_timeline("blocked", message); self.audio.speak(message)
        finally:
            perf_summary = profiler.format_perf_summary()
            if perf_summary:
                self.hud.post_log(f"Latency Profile: {perf_summary}")
            event_tag = intent.name if 'intent' in locals() else "unknown"
            profiler.flush(event_name=event_tag, request_text=text)
            self.watchdog.notify_finish()
            self.audio.set_command_busy(False)
            self.hud.post_status("IDLE")
            self._processing.release()

    def run(self) -> None:
        self.watchdog.start()
        missing = [name for name in ("pyautogui", "keyboard", "speech_recognition", "pyaudio") if importlib.util.find_spec(name) is None]
        self.hud.post_log(f"Runtime: {sys.executable}")
        if missing:
            self.hud.post_log("Missing runtime modules: " + ", ".join(missing) + ". Launch with outputs/Launch_JARVIS.vbs.")
        self.hud.post_log(f"Speech backend: {self.audio.tts_backend}. J.A.R.V.I.S. will speak responses and safety prompts.")

        # Launch real subsystem boot sequence in non-blocking background thread
        if hasattr(self, "boot_manager") and self.boot_manager:
            self.boot_manager.run_async(self)
        else:
            if hasattr(self.hud, "root"):
                self.hud.root.after(400, self.trigger_startup_salute)
            else:
                self.trigger_startup_salute()

        if SETTINGS.continuous_voice_enabled:
            if hasattr(self.hud, "root"):
                self.hud.root.after(1000, self.toggle_voice)
            else:
                self.toggle_voice()
        if hasattr(self.hud, "root"):
            def _on_hud_close() -> None:
                if self.hardware_monitor:
                    try:
                        self.hardware_monitor.stop()
                    except Exception:
                        pass
                try:
                    self.hud.root.destroy()
                except Exception:
                    pass
            self.hud.root.protocol("WM_DELETE_WINDOW", _on_hud_close)

        self.hud.run()


if __name__ == "__main__":
    if "--doctor" in sys.argv:
        from core.doctor import DoctorDiagnostic
        doc = DoctorDiagnostic()
        sys.exit(0 if doc.print_report() else 1)
    Jarvis().run()
