"""Ollama/Qwen planning client with strict, local GUI-tool schemas."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional
from urllib.error import URLError
from urllib.request import Request, urlopen

from config import SETTINGS
from core.models import HybridRoutingMode, ModelCapability, ModelOrchestrator, OllamaAdapter, OpenAICompatibleAdapter
from core.models.hybrid_router import load_model_preferences, save_model_preferences
from core.security.audit_log import redact_secrets
from voice.text_cleaner import TextCleaner

SYSTEM_PROMPT = """You are J.A.R.V.I.S., a composed Windows desktop assistant. Plan and act with the supplied desktop and GUI tools.
For ordinary conversation, respond naturally, helpfully, and briefly without calling a tool. Never use type_in_focused_app to answer or chat with the user;
only use type_in_focused_app when the user explicitly requests typing text into an application. When the user asks to open
a known website such as YouTube, call open_website directly (with browser='chrome' if Chrome is requested); never open
a browser and then type a URL. To open Command Prompt, call open_command_prompt. To open files, folders, or directories, call open_file_or_folder.
Inspect UI before and after ambiguous GUI operations. For destructive or external-send actions, call the relevant tool; it will request human approval if Sandbox mode is active.
Be concise and return a brief spoken-ready response after tool use."""

SPOKEN_PERSONA_PROMPT = """You are J.A.R.V.I.S., a witty, highly intelligent, and composed British personal assistant (inspired by Tony Stark's J.A.R.V.I.S.).
Speak directly, warmly, and concisely. Keep answers conversational, vivid, and spoken-word friendly (1 to 3 short sentences usually suffice, unless in-depth explanation is specifically requested).
Never format output with raw markdown symbols like **bold**, headers, or bullet points because your words will be read aloud through speech synthesis.
Never emit robotic JSON or tool calls during casual conversation. Be naturally engaging, polite, and helpful."""

TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {"type": "function", "function": {"name": name, "description": desc, "parameters": schema}}
    for name, desc, schema in [
        ("inspect_active_ui", "Read foreground window and visible UI labels.", {"type": "object", "properties": {}}),
        ("open_application", "Open a known app, shortcut, or Windows URI.", {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}),
        ("focus_window", "Focus a window by title fragment.", {"type": "object", "properties": {"title_contains": {"type": "string"}}, "required": ["title_contains"]}),
        ("click_ui_element", "Click a verified screen coordinate.", {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}, "clicks": {"type": "integer"}}, "required": ["x", "y"]}),
        ("type_in_focused_app", "Type text into the active control.", {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}),
        ("press_shortcut", "Press a keyboard chord.", {"type": "object", "properties": {"keys": {"type": "array", "items": {"type": "string"}}}, "required": ["keys"]}),
        ("open_website", "Open a URL or configured site alias directly in a browser. Use this for YouTube rather than typing in Chrome.", {"type": "object", "properties": {"url_or_alias": {"type": "string"}, "browser": {"type": "string", "enum": ["default", "chrome"]}}, "required": ["url_or_alias"]}),
        ("search_web_in_browser", "Search the web in the browser.", {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}),
        ("adjust_system_volume", "Raise or lower volume by steps.", {"type": "object", "properties": {"delta_percent": {"type": "integer", "minimum": -100, "maximum": 100}}, "required": ["delta_percent"]}),
        ("arrange_windows", "Snap or resize active window.", {"type": "object", "properties": {"direction": {"type": "string", "enum": ["left", "right", "maximize", "minimize"]}}, "required": ["direction"]}),
        ("close_window", "Close active window; requires confirmation.", {"type": "object", "properties": {}}),
        ("delete_focused_item", "Delete selected item; requires confirmation.", {"type": "object", "properties": {}}),
        ("submit_focused_form", "Send or submit focused form; requires confirmation.", {"type": "object", "properties": {}}),
        ("media_control", "Control media playback (play_pause, next, previous, stop, volume_up, volume_down, mute).", {"type": "object", "properties": {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop", "volume_up", "volume_down", "mute"]}}, "required": ["action"]}),
        ("run_script", "Execute a local script file under confirmation guard.", {"type": "object", "properties": {"script_path": {"type": "string"}, "dry_run": {"type": "boolean"}}, "required": ["script_path"]}),
        ("system_info", "Inspect safe system diagnostics (CPU, RAM, disk, battery, OS).", {"type": "object", "properties": {"include_battery": {"type": "boolean"}}}),
        ("open_command_prompt", "Open Windows Command Prompt (cmd.exe) in a new visible console window.", {"type": "object", "properties": {"command": {"type": "string"}}}),
        ("open_file_or_folder", "Open a file, folder, or directory path in Windows Explorer or default associated app.", {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}),
    ]
]
_TOOL_NAMES = {item["function"]["name"] for item in TOOL_SCHEMAS}
# A smaller local model can emit an otherwise valid call as JSON text instead
# of Ollama's native tool_calls field. Never recover input/click/submit calls
# from text: those require a stronger structured channel and explicit safety.
_TEXT_TOOL_ALLOWLIST = {
    "inspect_active_ui", "open_application", "focus_window", "open_website",
    "search_web_in_browser", "adjust_system_volume", "arrange_windows",
    "media_control", "run_script", "system_info", "open_command_prompt", "open_file_or_folder",
}


@dataclass
class BrainReply:
    text: str
    tool_calls: List[Dict[str, Any]]


class OllamaBrain:
    def __init__(self, orchestrator: Optional[ModelOrchestrator] = None) -> None:
        self.model: Optional[str] = None
        self.endpoint: Optional[str] = None
        self.last_latency_ms: float = 0.0
        self.last_usage_tokens: int = 0
        self.last_provider: str = "ollama"
        self.last_model: Optional[str] = None
        self.last_is_local: bool = True
        self.last_route_reason: str = ""
        self.last_error: Optional[str] = None
        self.hud_provider_mode: str = "AUTO"
        self.selected_local_model: str = ""
        self.selected_cloud_model: str = ""
        if orchestrator is not None:
            self.orchestrator = orchestrator
        else:
            ollama_adapter = OllamaAdapter(
                base_url=SETTINGS.ollama_url.rstrip("/"),
                urlopen_fn=lambda req, timeout=60.0: urlopen(req, timeout=timeout),
            )
            adapters: Dict[str, Any] = {"ollama": ollama_adapter}
            oai_url = (os.environ.get("JARVIS_OPENAI_BASE_URL", "") or getattr(SETTINGS, "openai_base_url", "")).strip()
            if oai_url:
                adapters["openai_compatible"] = OpenAICompatibleAdapter(
                    base_url=oai_url,
                    api_key=os.environ.get("JARVIS_OPENAI_API_KEY"),
                )
            self.orchestrator = ModelOrchestrator(adapters=adapters)
            try:
                mode_str = getattr(SETTINGS, "hybrid_mode", "local_first")
                self.orchestrator.hybrid_router.set_mode(HybridRoutingMode(mode_str))
                self.orchestrator.hybrid_router.max_session_cost_usd = float(
                    getattr(SETTINGS, "max_session_cost_usd", 0.50)
                )
            except Exception:
                pass
            cloud_model = getattr(SETTINGS, "cloud_model", "").strip()
            if oai_url and cloud_model and cloud_model != "auto_free":
                is_free = cloud_model.endswith(":free")
                self.orchestrator.registry.register(
                    ModelCapability(
                        name=cloud_model,
                        provider="openai_compatible",
                        context_window=32768,
                        tier="heavy",
                        is_local=False,
                        cost_per_1k_prompt_usd=0.0 if is_free else 0.002,
                        cost_per_1k_completion_usd=0.0 if is_free else 0.006,
                    )
                )

            try:
                prefs = load_model_preferences()
                saved_mode = str(prefs.get("hud_mode", "")).upper()
                self.selected_local_model = str(prefs.get("local_model", "") or "")
                self.selected_cloud_model = str(prefs.get("cloud_model", "") or "")
                if saved_mode in {"LOCAL", "ONLINE", "AUTO"}:
                    self.set_hud_provider_mode(
                        saved_mode,
                        selected_model=(self.selected_local_model if saved_mode == "LOCAL" else self.selected_cloud_model if saved_mode == "ONLINE" else None),
                        persist=False,
                    )
            except Exception:
                pass

    def get_cloud_models(self) -> List[str]:
        """Return configured non-local (cloud) model IDs from the capability registry."""
        models = [c.name for c in self.orchestrator.registry.list_models() if not c.is_local]
        cfg_model = getattr(SETTINGS, "cloud_model", "").strip()
        if cfg_model and cfg_model != "auto_free" and cfg_model not in models:
            models.insert(0, cfg_model)
        return models

    def is_ollama_available(self) -> bool:
        try:
            self._get_json("/api/tags")
            return True
        except Exception:
            return False

    def is_cloud_configured(self) -> bool:
        adapter = self.orchestrator.adapters.get("openai_compatible")
        return adapter is not None and bool(getattr(adapter, "api_key", ""))

    def set_hud_provider_mode(
        self,
        hud_mode: str,
        selected_model: Optional[str] = None,
        *,
        persist: bool = True,
    ) -> Dict[str, Any]:
        """Switch HUD provider mode ('LOCAL', 'ONLINE', 'AUTO') and optional model."""
        mode_up = (hud_mode or "AUTO").strip().upper()
        if mode_up not in {"LOCAL", "ONLINE", "AUTO"}:
            mode_up = "AUTO"
        self.hud_provider_mode = mode_up
        chosen_model = (selected_model or "").strip()

        if mode_up == "LOCAL":
            if chosen_model:
                self.selected_local_model = chosen_model
                self.orchestrator.hybrid_router.set_mode(
                    HybridRoutingMode.MANUAL, manual_model=chosen_model, strict_provider=True
                )
            else:
                self.orchestrator.hybrid_router.set_mode(
                    HybridRoutingMode.OFFLINE_ONLY, manual_model=None, strict_provider=True
                )
        elif mode_up == "ONLINE":
            if chosen_model:
                self.selected_cloud_model = chosen_model
                if self.orchestrator.registry.get(chosen_model) is None:
                    is_free = chosen_model.endswith(":free")
                    self.orchestrator.registry.register(
                        ModelCapability(
                            name=chosen_model,
                            provider="openai_compatible",
                            context_window=32768,
                            tier="heavy",
                            is_local=False,
                            cost_per_1k_prompt_usd=0.0 if is_free else 0.002,
                            cost_per_1k_completion_usd=0.0 if is_free else 0.006,
                        )
                    )
                self.orchestrator.hybrid_router.set_mode(
                    HybridRoutingMode.MANUAL, manual_model=chosen_model, strict_provider=True
                )
            else:
                self.orchestrator.hybrid_router.set_mode(
                    HybridRoutingMode.CLOUD_FIRST, manual_model=None, strict_provider=True
                )
        else:
            self.orchestrator.hybrid_router.set_mode(
                HybridRoutingMode.AUTOMATIC_HYBRID, manual_model=None, strict_provider=False
            )

        if persist:
            try:
                save_model_preferences(
                    {
                        "hud_mode": self.hud_provider_mode,
                        "local_model": self.selected_local_model,
                        "cloud_model": self.selected_cloud_model,
                    }
                )
            except Exception:
                pass

        return {
            "hud_mode": self.hud_provider_mode,
            "selected_model": chosen_model or (self.selected_local_model if mode_up == "LOCAL" else self.selected_cloud_model),
            "cloud_configured": self.is_cloud_configured(),
        }

    def _endpoints(self) -> Iterable[str]:
        """Yield the configured local endpoint and an IPv4 loopback fallback."""
        return dict.fromkeys((SETTINGS.ollama_url.rstrip("/"), SETTINGS.ollama_fallback_url.rstrip("/"))).keys()

    def _get_json(self, path: str) -> Dict[str, Any]:
        failures: list[str] = []
        for endpoint in self._endpoints():
            try:
                with urlopen(endpoint + path, timeout=10) as response:
                    self.endpoint = endpoint
                    return json.loads(response.read().decode("utf-8"))
            except (URLError, OSError) as exc:
                failures.append(f"{endpoint}: {exc}")
        raise URLError("; ".join(failures))

    def get_installed_models(self) -> List[str]:
        """Return list of model tags currently installed in local Ollama."""
        try:
            running = self._get_json("/api/ps").get("models", [])
            tags = self._get_json("/api/tags").get("models", [])
            installed = running + tags
            return list(dict.fromkeys(m.get("name", "") for m in installed if m.get("name")))
        except Exception:
            return []

    def detect_model(self) -> str:
        try:
            running = self._get_json("/api/ps").get("models", [])
            tags = self._get_json("/api/tags").get("models", [])
        except (URLError, OSError) as exc:
            raise RuntimeError(f"Ollama is unavailable at {SETTINGS.ollama_url}: {exc}") from exc
        installed = running + tags
        names = [m.get("name", "") for m in installed]
        for preferred in SETTINGS.preferred_models:
            if preferred in names:
                self.model = preferred
                return preferred
        # Current Ollama exposes the parameter count in details rather than
        # necessarily encoding it in the local tag (for example qwen3:latest).
        candidate = next(
            (m.get("name", "") for m in installed
             if "qwen" in m.get("name", "").lower()
             and "30" in str(m.get("details", {}).get("parameter_size", "")).lower()
             and "b" in str(m.get("details", {}).get("parameter_size", "")).lower()),
            None,
        )
        # If users intentionally installed a smaller Qwen model, prefer it to
        # a hard failure. Exact configured tags above still take precedence.
        if not candidate:
            candidate = next((n for n in names if "qwen" in n.lower() and ("coder" in n.lower() or "qwen2.5" in n.lower())), None)
        if not candidate:
            raise RuntimeError("No compatible local Qwen model found. Install one of the configured Qwen model tags in Ollama.")
        self.model = candidate
        return candidate

    def chat(
        self,
        messages: List[Dict[str, Any]],
        model_override: Optional[str] = None,
        system_prompt_addon: Optional[str] = None,
        abort_event: Optional[Any] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        complexity: str = "fast",
        privacy_sensitive: bool = False,
        contains_local_memory: bool = False,
        use_hybrid: bool = False,
    ) -> BrainReply:
        if abort_event and abort_event.is_set():
            return BrainReply("", [])
        self.last_error = None
        sys_prompt = SYSTEM_PROMPT
        if system_prompt_addon:
            sys_prompt = f"{SYSTEM_PROMPT}\n\n[Active Mode Guidance]: {system_prompt_addon}"
        
        endpoint = (self.endpoint or SETTINGS.ollama_url).rstrip("/")
        if "ollama" in self.orchestrator.adapters and isinstance(self.orchestrator.adapters["ollama"], OllamaAdapter):
            self.orchestrator.adapters["ollama"].base_url = endpoint

        full_messages = [{"role": "system", "content": sys_prompt}, *messages]
        try:
            if use_hybrid or model_override is None and self.hud_provider_mode in {"ONLINE", "LOCAL"}:
                resp, decision = self.orchestrator.generate_hybrid(
                    full_messages,
                    complexity=complexity,
                    tools=tools if tools is not None else TOOL_SCHEMAS,
                    privacy_sensitive=privacy_sensitive,
                    contains_local_memory=contains_local_memory,
                    timeout_s=SETTINGS.request_timeout_s,
                    abort_event=abort_event,
                )
                self.last_route_reason = decision.reason
            else:
                model = model_override or self.model or self.detect_model()
                fallback_model = getattr(SETTINGS, "fast_model", "qwen2.5-coder:7b")
                fallbacks = [fallback_model] if model != fallback_model else []
                resp = self.orchestrator.generate(
                    full_messages,
                    model=model,
                    fallback_models=fallbacks,
                    tools=tools if tools is not None else TOOL_SCHEMAS,
                    timeout_s=SETTINGS.request_timeout_s,
                    abort_event=abort_event,
                )
            self.last_latency_ms = resp.latency_ms
            self.last_usage_tokens = resp.usage.total_tokens
            self.last_model = resp.model or self.orchestrator.last_actual_model
            self.last_provider = resp.provider or self.orchestrator.last_actual_provider or "ollama"
            self.last_is_local = self.last_provider == "ollama"
            content = resp.text
            tool_calls = list(resp.tool_calls)
        except InterruptedError:
            return BrainReply("", [])
        except Exception as exc:
            if abort_event and abort_event.is_set():
                return BrainReply("", [])
            safe_err = redact_secrets(str(exc))
            self.last_error = safe_err
            raise RuntimeError(f"Inference failed ({self.hud_provider_mode}): {safe_err}") from exc

        if not tool_calls:
            tool_calls = self._parse_text_tool_calls(content)
            if tool_calls:
                content = ""
            else:
                content = self.clean_spoken_response(content)
        return BrainReply(content, tool_calls)

    def stream_chat_sentences(
        self,
        messages: List[Dict[str, Any]],
        model_override: Optional[str] = None,
        system_prompt_addon: Optional[str] = None,
        is_casual_chat: bool = True,
        abort_event: Optional[Any] = None,
        complexity: str = "fast",
        privacy_sensitive: bool = False,
        contains_local_memory: bool = False,
        use_hybrid: bool = False,
    ) -> Iterable[str]:
        """Stream conversational replies from the active provider, yielding complete sentences for real-time TTS."""
        if abort_event and abort_event.is_set():
            return
        self.last_error = None
        sys_prompt = SPOKEN_PERSONA_PROMPT if is_casual_chat else SYSTEM_PROMPT
        if system_prompt_addon:
            sys_prompt = f"{sys_prompt}\n\n[Active Mode Guidance]: {system_prompt_addon}"

        endpoint = (self.endpoint or SETTINGS.ollama_url).rstrip("/")
        if "ollama" in self.orchestrator.adapters and isinstance(self.orchestrator.adapters["ollama"], OllamaAdapter):
            self.orchestrator.adapters["ollama"].base_url = endpoint

        full_messages = [{"role": "system", "content": sys_prompt}, *messages]
        buffer = ""
        delimiter_re = re.compile(r"([.?!]+(?:\s+|\n+|$))")

        try:
            if use_hybrid or (model_override is None and self.hud_provider_mode in {"ONLINE", "LOCAL"}):
                token_iter, decision = self.orchestrator.stream_hybrid(
                    full_messages,
                    complexity=complexity,
                    privacy_sensitive=privacy_sensitive,
                    contains_local_memory=contains_local_memory,
                    timeout_s=SETTINGS.request_timeout_s,
                    abort_event=abort_event,
                )
                self.last_route_reason = decision.reason
            else:
                model = model_override or self.model or self.detect_model()
                fallback_model = getattr(SETTINGS, "fast_model", "qwen2.5-coder:7b")
                fallbacks = [fallback_model] if model != fallback_model else []
                token_iter = self.orchestrator.stream(
                    full_messages,
                    model=model,
                    fallback_models=fallbacks,
                    timeout_s=SETTINGS.request_timeout_s,
                    abort_event=abort_event,
                )
            for token in token_iter:
                if abort_event and abort_event.is_set():
                    return
                if not token:
                    continue
                buffer += token
                parts = delimiter_re.split(buffer)
                if len(parts) > 1:
                    sentence = "".join(parts[:-1]).strip()
                    buffer = parts[-1]
                    cleaned = TextCleaner.clean_for_speech(sentence)
                    if cleaned:
                        if abort_event and abort_event.is_set():
                            return
                        yield cleaned
            if buffer.strip() and not (abort_event and abort_event.is_set()):
                tail = TextCleaner.clean_for_speech(buffer.strip())
                if tail:
                    yield tail
            self.last_model = self.orchestrator.last_actual_model
            self.last_provider = self.orchestrator.last_actual_provider or "ollama"
            self.last_is_local = self.last_provider == "ollama"
        except Exception as exc:
            if abort_event and abort_event.is_set():
                return
            safe_err = redact_secrets(str(exc))
            self.last_error = safe_err
            yield f"I apologize, sir, but the {self.hud_provider_mode} model link encountered an issue: {safe_err}"
            return

        if buffer.strip() and not (abort_event and abort_event.is_set()):
            cleaned = TextCleaner.clean_for_speech(buffer)
            if cleaned:
                yield cleaned

    @staticmethod
    def clean_spoken_response(text: str) -> str:
        """If a small model emits a JSON blob containing a conversational reply or type_in_focused_app,
        extract the natural human message instead of returning raw JSON."""
        stripped = text.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                data = json.loads(stripped)
                if isinstance(data, dict):
                    if data.get("name") == "type_in_focused_app":
                        args = data.get("arguments", {})
                        if isinstance(args, dict) and "text" in args:
                            return str(args["text"])
                    for key in ("response", "message", "text", "content", "reply"):
                        if key in data and isinstance(data[key], str):
                            return data[key]
            except Exception:
                pass
        return text

    @staticmethod
    def _parse_text_tool_calls(content: str) -> List[Dict[str, Any]]:
        """Recover safe JSON tool calls emitted as text by local models."""
        decoder = json.JSONDecoder()
        calls: List[Dict[str, Any]] = []

        # Check markdown blocks first, then the full content
        clean_blocks = re.findall(r"```(?:json)?\s*([\s\S]*?)\s*```", content)
        search_targets = clean_blocks + [content]

        for target in search_targets:
            for index, character in enumerate(target):
                if character != "{":
                    continue
                try:
                    candidate, _ = decoder.raw_decode(target[index:])
                except json.JSONDecodeError:
                    continue
                if not isinstance(candidate, dict):
                    continue
                name = str(candidate.get("name") or candidate.get("tool") or candidate.get("function") or "")
                arguments = candidate.get("arguments", candidate.get("params", candidate.get("args", {})))
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except Exception:
                        arguments = {}
                if name in _TOOL_NAMES and name in _TEXT_TOOL_ALLOWLIST and isinstance(arguments, dict):
                    calls.append({"function": {"name": name, "arguments": arguments}})
                    return calls
        return calls
