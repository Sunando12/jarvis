"""Low-latency, deterministic routing for safe everyday desktop requests."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from config import SETTINGS


@dataclass(frozen=True)
class RoutedIntent:
    name: str
    confidence: float
    tool: str | None = None
    arguments: dict[str, Any] | None = None


class IntentRouter:
    def __init__(self) -> None:
        self._custom_patterns: list[tuple[re.Pattern[str], str, float, str | None, dict[str, Any]]] = []

    def register_custom_pattern(
        self,
        pattern: str,
        intent_name: str,
        confidence: float = 0.95,
        tool: str | None = None,
        arguments: dict[str, Any] | None = None,
    ) -> None:
        """Register a dynamic regex pattern from plugins or user extensions."""
        if not hasattr(self, "_custom_patterns"):
            self._custom_patterns = []
        self._custom_patterns.append((re.compile(pattern, re.IGNORECASE), intent_name, confidence, tool, arguments or {}))

    def route(self, text: str) -> RoutedIntent:
        normalized = " ".join(text.lower().replace("jarvis", "").replace("please", "").split())
        browser = "chrome" if "chrome" in normalized else "default"

        # Check plugin-registered custom patterns first
        for pattern, intent_name, conf, tool, default_args in getattr(self, "_custom_patterns", []):
            m = pattern.search(normalized)
            if m:
                args = dict(default_args)
                if m.groupdict():
                    args.update(m.groupdict())
                return RoutedIntent(intent_name, conf, tool, args)

        # ── Mode switching ──────────────────────────────────────────────
        mode_match = re.search(r"\b(?:switch to|set mode to|enable)?\s*(chat|coding|focus|hardware|default)\s+mode\b", normalized)
        if mode_match:
            return RoutedIntent("switch_mode", 0.98, arguments={"mode": mode_match.group(1)})
        if re.search(r"\b(what mode|current mode)\b", normalized):
            return RoutedIntent("query_mode", 0.95)

        # ── Sandbox Mode Toggles & Queries ──────────────────────────────
        if re.search(r"\b(sandbox status|is sandbox (?:on|off|active|enabled)|what is sandbox)\b", normalized):
            return RoutedIntent("query_sandbox", 0.95)
        if re.search(r"\b(enable sandbox|turn on sandbox|activate sandbox|sandbox on)\b", normalized):
            return RoutedIntent("set_sandbox", 0.99, arguments={"enabled": True})
        if re.search(r"\b(disable sandbox|turn off sandbox|deactivate sandbox|sandbox off|unlock sandbox)\b", normalized):
            return RoutedIntent("set_sandbox", 0.99, arguments={"enabled": False})
        if re.search(r"\b(toggle sandbox|switch sandbox)\b", normalized) or normalized == "sandbox":
            return RoutedIntent("toggle_sandbox", 0.99)

        # ── Voice Lock Toggles & Queries ───────────────────────────────
        if re.search(r"\b(voice lock status|is voice lock (?:on|off|active|enabled)|what is voice lock)\b", normalized):
            return RoutedIntent("query_voice_lock", 0.95)
        if re.search(r"\b(enable voice lock|turn on voice lock|activate voice lock|voice lock on|lock voice)\b", normalized):
            return RoutedIntent("set_voice_lock", 0.99, arguments={"enabled": True})
        if re.search(r"\b(disable voice lock|turn off voice lock|deactivate voice lock|voice lock off|unlock voice)\b", normalized):
            return RoutedIntent("set_voice_lock", 0.99, arguments={"enabled": False})
        if re.search(r"\b(toggle voice lock|switch voice lock)\b", normalized) or normalized == "voice lock":
            return RoutedIntent("toggle_voice_lock", 0.99)

        # ── Command Prompt / CMD ────────────────────────────────────────
        if re.search(r"\b(open|launch|start|run)\s+(?:the\s+)?(command prompt|cmd|terminal|cmd\.exe)\b", normalized) or normalized in {"cmd", "open cmd", "terminal"}:
            cmd_arg = None
            custom_cmd = re.search(r"\b(?:cmd|command prompt)\s+(?:with|running|and run)\s+(.+)", normalized)
            if custom_cmd:
                cmd_arg = custom_cmd.group(1).strip()
            return RoutedIntent("open_command_prompt", 0.98, "open_command_prompt", {"command": cmd_arg} if cmd_arg else {})

        # ── Windows Clock / Alarms / Timer ──────────────────────────────
        if re.search(r"\b(open|launch|show|start)\s+(?:the\s+)?(clock|alarms?|timer|stopwatch|clock app)\b", normalized) or normalized in {"open clock", "show clock", "clock"}:
            return RoutedIntent("open_application", 0.98, "open_application", {"name": "ms-clock:"})

        # ── Task Manager ────────────────────────────────────────────────
        if re.search(r"\b(open|launch|show|start)\s+(?:the\s+)?(task manager|taskmgr|processes|process manager)\b", normalized) or normalized in {"task manager", "open taskmgr", "taskmgr"}:
            return RoutedIntent("open_application", 0.98, "open_application", {"name": "taskmgr.exe"})

        # ── Clipboard operations ────────────────────────────────────────
        if re.search(r"\b(read|get|check|show|inspect)\s+(?:the\s+)?clipboard\b|\bwhat(?:'s| is) on (?:the|my) clipboard\b|\bclipboard content\b", normalized):
            return RoutedIntent("get_clipboard_text", 0.98, "get_clipboard_text", {})
        copy_match = re.search(r"\b(?:copy to clipboard|set clipboard to)\s+(.+)$", text, re.IGNORECASE)
        if copy_match:
            copy_text = copy_match.group(1).strip().strip('"').strip("'")
            return RoutedIntent("set_clipboard_text", 0.98, "set_clipboard_text", {"text": copy_text})

        # ── Files & Folders ─────────────────────────────────────────────
        file_folder_match = re.search(
            r"\b(?:open|show|browse|explore|navigate to)\s+(?:folder|directory|file|path)\s+(.+)$",
            text,
            re.IGNORECASE,
        )
        if file_folder_match:
            raw_path = file_folder_match.group(1).strip().strip('"').strip("'")
            return RoutedIntent("open_file_or_folder", 0.98, "open_file_or_folder", {"path": raw_path})

        # Direct drive/absolute path detection (e.g., "open C:\Users\..." or "C:\...")
        drive_path_match = re.search(r"(?:open\s+)?([a-zA-Z]:\\[^\t\r\n]+)", text)
        if drive_path_match:
            return RoutedIntent("open_file_or_folder", 0.97, "open_file_or_folder", {"path": drive_path_match.group(1).strip().strip('"').strip("'")})

        # ── Calendar shortcut ───────────────────────────────────────────
        if re.search(r"\b(open|show|go to|launch)\b.*\bcalendar\b", normalized):
            return RoutedIntent("open_calendar", 0.98, "open_website",
                                {"url_or_alias": "calendar", "browser": browser})

        # ── Startup & Session Briefing ──────────────────────────────────
        if re.search(r"\b(?:give me a\s+)?(?:morning\s+|session\s+)?briefing\b|\bstatus briefing\b|\bbrief me\b", normalized):
            return RoutedIntent("session_briefing", 0.98)

        # ── Active Context ──────────────────────────────────────────────
        if re.search(r"\b(?:what am i doing|current context|active context|analyze context)\b", normalized):
            return RoutedIntent("get_active_context", 0.98, "get_active_context", {})

        # ── Vision & Screen Capture / Analysis ─────────────────────────
        if re.search(r"\b(?:take|capture|grab|save)\s+(?:a\s+)?screenshot\b|^screenshot$", normalized):
            return RoutedIntent("capture_screenshot", 0.98, "capture_screenshot", {})

        if re.search(
            r"\b(?:analyze\s+(?:(?:the|my)\s+)?screen|what(?:'s|\s+is)\s+(?:visible\s+)?on\s+(?:the|my)\s+screen|"
            r"inspect\s+(?:(?:the|my)\s+)?screen|read\s+(?:(?:the|my)\s+)?screen|look\s+at\s+(?:the|my)\s+screen|"
            r"describe\s+(?:the|my)\s+screen|see\s+my\s+screen)\b",
            normalized,
        ):
            return RoutedIntent("analyze_screen", 0.98, "analyze_screen", {"prompt": normalized})

        # ── Spotify Web API Status & Controls (before media_control) ────
        if re.search(r"\b(?:what(?:'s|\s+is)\s+playing\s+on\s+spotify|spotify\s+status|current\s+spotify\s+(?:track|song))\b", normalized):
            return RoutedIntent("spotify_status", 0.98, "spotify_status", {})
        if re.search(r"\b(?:authorize|connect|login\s+to)\s+spotify\b", normalized):
            return RoutedIntent("spotify_playback", 0.98, "spotify_playback", {"action": "auth"})
        if re.search(r"\bspotify\s+devices\b", normalized):
            return RoutedIntent("spotify_playback", 0.98, "spotify_playback", {"action": "devices"})
        if re.search(r"\bpause\s+spotify\b", normalized):
            return RoutedIntent("spotify_playback", 0.98, "spotify_playback", {"action": "pause"})
        if re.search(r"\bresume\s+spotify\b", normalized):
            return RoutedIntent("spotify_playback", 0.98, "spotify_playback", {"action": "resume"})
        if re.search(r"\b(?:next|skip)\s+(?:track\s+|song\s+)?on\s+spotify\b", normalized):
            return RoutedIntent("spotify_playback", 0.98, "spotify_playback", {"action": "next"})
        if re.search(r"\b(?:previous|prev|back)\s+(?:track\s+|song\s+)?on\s+spotify\b", normalized):
            return RoutedIntent("spotify_playback", 0.98, "spotify_playback", {"action": "previous"})
        sp_vol = re.search(r"\bspotify\s+volume\s+(?:to\s+)?(\d{1,3})\b", normalized)
        if sp_vol:
            return RoutedIntent(
                "spotify_playback",
                0.98,
                "spotify_playback",
                {"action": "volume", "volume_percent": max(0, min(100, int(sp_vol.group(1))))},
            )

        # ── Knowledge Base & Notes Search ───────────────────────────────
        kb_search = re.search(r"\b(?:search|find in)\s+(?:notes|knowledge base|knowledge|project|docs?|codebase)\s+(?:for\s+)?(.+)", normalized)
        if kb_search:
            return RoutedIntent("search_knowledge_base", 0.98, "search_knowledge_base", {"query": kb_search.group(1).strip()})

        # ── Quick Macros & Routines ─────────────────────────────────────
        macro_match = re.search(r"\b(?:run|execute)\s+macro\s+([a-zA-Z0-9_\-]+)\b", normalized)
        if macro_match:
            return RoutedIntent("run_macro", 0.98, "run_macro", {"macro_name": macro_match.group(1).strip()})

        # ── Spotify Search (search on/in spotify or play on spotify) ────
        spotify_search = re.search(r"\b(?:search\s+spotify\s+for|search\s+on\s+spotify\s+for|search\s+(?:on\s+spotify|spotify)|play\s+on\s+spotify)\s+(.+)", text, re.IGNORECASE)
        if spotify_search:
            raw_q = spotify_search.group(1).strip()
            clean_q = re.sub(r"^for\s+", "", raw_q, flags=re.IGNORECASE).strip()
            return RoutedIntent("open_spotify_search", 0.98, "open_spotify_search", {"query": clean_q})

        # ── Spotify Song Playback (Hardcoded Routing) ────────────────────
        clean_text = text.strip()
        song_play_match = re.search(
            r"\b(?:search\s+and\s+)?play\s+(?:the\s+song\s+|the\s+track\s+|track\s+|song\s+)?(.+?)(?:\s+(?:on|in)\s+spotify)?$",
            clean_text,
            re.IGNORECASE,
        )
        if not song_play_match:
            song_play_match = re.search(
                r"\b(?:put\s+on|listen\s+to)\s+(?:the\s+song\s+|the\s+track\s+|track\s+|song\s+)?(.+?)(?:\s+(?:on|in)\s+spotify)?$",
                clean_text,
                re.IGNORECASE,
            )

        if song_play_match:
            candidate_song = song_play_match.group(1).strip().strip('"').strip("'")
            # Exclude generic media commands or game commands
            generic_media_tokens = {"music", "song", "track", "media", "playback", "spotify", "it", "", "something"}
            if candidate_song.lower() not in generic_media_tokens:
                if not candidate_song.lower().startswith(("with ", "a game", "games")):
                    return RoutedIntent(
                        "play_spotify_song",
                        0.99,
                        "play_spotify_song",
                        {"song_name": candidate_song},
                    )

        # ── Spotify Search ──────────────────────────────────────────────
        spotify_search = re.search(r"\b(?:search\s+spotify\s+for|search\s+on\s+spotify\s+for|search\s+(?:on\s+spotify|spotify))\s+(.+)", text, re.IGNORECASE)
        if spotify_search:
            raw_q = spotify_search.group(1).strip()
            clean_q = re.sub(r"^for\s+", "", raw_q, flags=re.IGNORECASE).strip()
            return RoutedIntent("open_spotify_search", 0.98, "open_spotify_search", {"query": clean_q})

        # ── Do-Not-Disturb (DND) ────────────────────────────────────────
        if re.search(r"\b(enable|turn on|activate)\s+(?:do not disturb|dnd)\b", normalized):
            return RoutedIntent("toggle_dnd", 0.98, "toggle_dnd", {"enabled": True})
        if re.search(r"\b(disable|turn off|deactivate)\s+(?:do not disturb|dnd)\b", normalized):
            return RoutedIntent("toggle_dnd", 0.98, "toggle_dnd", {"enabled": False})

        # ── Plugin & Skill Queries ──────────────────────────────────────
        if re.search(r"\b(list|show|what)\s+(?:plugins|skills|extensions)\b", normalized):
            return RoutedIntent("list_plugins", 0.98, "list_plugins", {})

        # ── Greetings and conversational courtesies ────────────────────
        if re.search(r"\b(hello|hi|hey|greetings|good (morning|afternoon|evening))\b", normalized) or normalized in {"jarvis", "hey jarvis"}:
            return RoutedIntent("greeting", 0.98)
        if re.search(r"\bhow (are you|r u|are things)\b", normalized):
            return RoutedIntent("status_query", 0.98)
        if re.search(r"\b(who|what) are you\b", normalized):
            return RoutedIntent("identity_query", 0.98)
        if re.search(r"\b(thank you|thanks|thanks jarvis)\b", normalized):
            return RoutedIntent("gratitude", 0.98)

        # ── Hybrid AI Routing Mode Toggles & Queries ───────────────────
        if re.search(r"\b(hybrid status|routing mode|which ai provider|cloud or local)\b", normalized):
            return RoutedIntent("query_hybrid_mode", 0.96)
        hybrid_m = re.search(
            r"\b(?:switch to|set|use|enable)\s+(local[- ]first|cloud[- ]first|automatic[- ]hybrid|offline[- ]only)\b",
            normalized,
        )
        if hybrid_m:
            raw_m = hybrid_m.group(1).replace("-", "_").replace(" ", "_")
            return RoutedIntent("set_hybrid_mode", 0.98, arguments={"mode": raw_m})

        # ── Research & Evidence Synthesis ───────────────────────────────
        research_m = re.search(r"\b(?:research|investigate|deep dive into)\s+(.+)$", normalized)
        if research_m:
            return RoutedIntent("research", 0.97, arguments={"query": research_m.group(1).strip()})

        # ── Multi-step compound commands -> llm_planner ─────────────────
        if re.search(r"\b(?:and\s+then|then)\b", normalized) or (
            " and " in normalized
            and len(re.findall(r"\b(open|launch|take|capture|check|search|analyze|play|pause|close|run|inspect)\b", normalized)) >= 2
        ):
            return RoutedIntent("llm_planner", 0.90)

        # ── Known website aliases ───────────────────────────────────────
        for alias in SETTINGS.website_aliases:
            if alias in normalized and re.search(r"\b(open|go|navigate|launch|show)\b", normalized):
                return RoutedIntent("open_known_website", 0.99, "open_website", {"url_or_alias": alias, "browser": browser})

        # ── Web search ──────────────────────────────────────────────────
        search = re.search(r"(?:search(?: for)?|google)\s+(.+)", normalized)
        if search:
            return RoutedIntent("web_search", 0.97, "search_web_in_browser", {"query": search.group(1), "browser": browser})

        # ── Application aliases ─────────────────────────────────────────
        for alias in SETTINGS.application_aliases:
            if alias in normalized and re.search(r"\b(open|launch|start)\b", normalized):
                return RoutedIntent("open_application", 0.95, "open_application", {"name": alias})

        # ── Window management ───────────────────────────────────────────
        focus = re.search(r"\b(?:focus|switch to|bring up)\s+(.+)$", normalized)
        if focus:
            return RoutedIntent("focus_window", 0.94, "focus_window", {"title_contains": focus.group(1).strip()})
        if re.search(r"\b(?:maximize|maximise)\b", normalized):
            return RoutedIntent("maximize_window", 0.92, "arrange_windows", {"direction": "maximize"})
        if re.search(r"\b(?:minimize|minimise)\b", normalized):
            return RoutedIntent("minimize_window", 0.92, "arrange_windows", {"direction": "minimize"})
        if re.search(r"\bsnap\s+(left|right)\b", normalized):
            direction = "left" if "left" in normalized else "right"
            return RoutedIntent("snap_window", 0.92, "arrange_windows", {"direction": direction})
        if re.search(r"\bclose\s+(?:this\s+)?window\b", normalized):
            return RoutedIntent("close_window", 0.90, "close_window", {})

        # ── Volume ──────────────────────────────────────────────────────
        volume = re.search(r"\b(?:raise|increase|turn up|lower|decrease|turn down) (?:the )?volume(?: by)?\s*(\d+)?", normalized)
        if volume:
            amount = int(volume.group(1) or 5)
            if any(word in normalized for word in ("lower", "decrease", "down")):
                amount = -amount
            return RoutedIntent("adjust_volume", 0.94, "adjust_system_volume", {"delta_percent": amount})

        # ── Mute / unmute ───────────────────────────────────────────────
        if re.search(r"\b(mute|unmute|toggle mute)\b", normalized):
            return RoutedIntent("mute_toggle", 0.90)

        # ── Media controls ──────────────────────────────────────────────
        if re.search(r"\b(play|resume|unpause)\s+(music|song|track|spotify|media|playback)\b", normalized) or normalized in {"play", "resume", "unpause", "play music", "play song", "resume playback"}:
            return RoutedIntent("media_control", 0.98, "media_control", {"action": "play_pause"})
        if re.search(r"\bpause\s+(music|song|track|spotify|media|playback)\b", normalized) or normalized in {"pause", "pause music", "pause playback"}:
            return RoutedIntent("media_control", 0.98, "media_control", {"action": "play_pause"})
        if re.search(r"\bstop\s+(music|song|track|spotify|media|playback|audio)\b", normalized) or normalized in {"stop music", "stop playback"}:
            return RoutedIntent("media_control", 0.98, "media_control", {"action": "stop"})
        if re.search(r"\b(next|skip)\s*(song|track|music)?\b", normalized):
            return RoutedIntent("media_control", 0.98, "media_control", {"action": "next"})
        if re.search(r"\b(previous|prev|back)\s*(song|track|music)?\b", normalized):
            return RoutedIntent("media_control", 0.98, "media_control", {"action": "previous"})
        if normalized in {"play", "pause"}:
            return RoutedIntent("media_control", 0.95, "media_control", {"action": "play_pause"})

        # ── Time / date (conversational, no tool needed) ────────────────
        if re.search(r"\b(what(?:'s| is) the (?:time|date)|what time is it|tell me the time|current time|what day is it)\b", normalized):
            return RoutedIntent("tell_time", 0.98)

        # ── System diagnostics & hardware status ────────────────────────
        # 1. CPU specific query
        if re.search(r"\b(cpu|processor)\s*(usage|status|load|temp|temperature|health|percent)?\b|\bhow is (?:my\s+)?cpu\b", normalized):
            return RoutedIntent("system_info", 0.98, "system_info", {"include_battery": False, "target": "cpu"})

        # 2. GPU specific query (RTX 5050, graphics card, thermals, VRAM)
        if re.search(r"\b(gpu|graphics|graphics card|rtx|rtx 5050|5050|vram|video memory)\s*(usage|status|load|temp|temperature|health|percent)?\b|\bis (?:my\s+)?(?:gpu|rtx 5050) overheating\b", normalized):
            return RoutedIntent("system_info", 0.98, "system_info", {"include_battery": False, "target": "gpu"})

        # 3. RAM specific query (memory, DDR5, availability)
        if re.search(r"\b(ram|memory|ddr5)\s*(usage|status|amount|percent|free|available)?\b|\bhow much (?:ram|memory)\b", normalized):
            return RoutedIntent("system_info", 0.98, "system_info", {"include_battery": False, "target": "ram"})

        # ── Hardware Lab & Serial / Pinout ─────────────────────────────
        if re.search(r"\b(list\s+serial\s+ports|list\s+com\s+ports|scan\s+com\s+ports|check\s+serial|show\s+serial\s+ports)\b", normalized):
            return RoutedIntent("list_serial_ports", 0.98, "list_serial_ports", {})

        pinout_m = re.search(r"\b(?:pinout\s+(?:for|of)|lookup\s+pinout\s+for)\s+([a-z0-9_\-\s]+)$", normalized)
        if not pinout_m:
            pinout_m = re.search(r"\b(esp32|arduino(?:\s+uno)?|pico|raspberry\s+pi\s+pico|stm32|esp8266)\s+pinout\b", normalized)
        if pinout_m:
            board = pinout_m.group(1).strip()
            return RoutedIntent("lookup_pinout", 0.98, "lookup_pinout", {"board_or_chip": board})

        # ── Repo Sentinel & Git Status ─────────────────────────────────
        if re.search(r"\b(git\s+status|repo\s+status|check\s+git|uncommitted\s+changes|repository\s+status)\b", normalized):
            return RoutedIntent("get_repo_status", 0.98, "get_repo_status", {"repo_path": "."})

        # 4. Battery / General system & hardware telemetry query
        if re.search(r"\b(system (info|status|specs)|battery (status|level|percent)|disk space|hardware (status|telemetry|health|performance))\b", normalized):
            target = "battery" if "battery" in normalized else "all"
            return RoutedIntent("system_info", 0.98, "system_info", {"include_battery": True, "target": target})

        # ── Ambiguous bare commands (ask clarification instead of guessing) ──
        if normalized in {"open", "launch", "search", "find", "check", "run", "analyze", "capture", "play something", "open something"}:
            return RoutedIntent(
                "clarify",
                0.95,
                arguments={"prompt": f"Could you clarify what you want me to {normalized}?"},
            )

        # ── Explicit GUI / Desktop action keywords (require planner + tool execution) ──
        if re.search(
            r"\b(click|press|type|delete|close window|minimize|maximize|snap|inspect ui|"
            r"screenshot|screen|spotify|volume|clipboard|open|launch|start|play|pause|stop|skip|"
            r"search|find|check|scan|run|execute|inspect|analyze|capture|flash|connect|toggle|adjust|show me|list)\b",
            normalized,
        ):
            return RoutedIntent("llm_planner", 0.85)

        # ── Explicit coding keywords (require heavy coding planner) ──
        if re.search(r"\b(python|script|code|program|function|class|algorithm|debug|refactor|compile|regex|sql)\b", normalized):
            return RoutedIntent("llm_planner", 0.85)

        # ── Casual Chat / Q&A / Brainstorming Gate ──────────────────────
        # General knowledge questions, advice, stories, banter, or casual remarks
        if re.search(
            r"\b(what|why|how|who|when|where|which|can you|could you|explain|tell me|give me|"
            r"describe|suggest|recommend|think|opinion|meaning|define|joke|story|poem|talk|"
            r"feeling|tired|happy|sad|bored|remember|favorite|favourite)\b",
            normalized,
        ):
            return RoutedIntent("chat_conversation", 0.90)

        # Multi-word queries with no action keywords default to natural chat
        if len(normalized.split()) >= 2:
            return RoutedIntent("chat_conversation", 0.75)

        return RoutedIntent("llm_planner", 0.0)
