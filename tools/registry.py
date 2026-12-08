"""Tool Registry with Pydantic validation and high-impact safety guards."""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple, Type
from pydantic import BaseModel, ValidationError

from tools.schemas import (
    AdjustVolumeArgs,
    ArrangeWindowsArgs,
    ClickUIElementArgs,
    CloseWindowArgs,
    DeleteFocusedItemArgs,
    FocusWindowArgs,
    GetClipboardArgs,
    InspectUIArgs,
    ListPluginsArgs,
    MediaControlArgs,
    OpenAppArgs,
    OpenCommandPromptArgs,
    OpenFileOrFolderArgs,
    OpenSpotifySearchArgs,
    PlaySpotifySongArgs,
    OpenWebsiteArgs,
    PressShortcutArgs,
    RunMacroArgs,
    RunScriptArgs,
    SearchKnowledgeBaseArgs,
    SearchWebArgs,
    SetClipboardArgs,
    SubmitFocusedFormArgs,
    AnalyzeScreenArgs,
    ListSerialPortsArgs,
    LookupPinoutArgs,
    GetRepoStatusArgs,
    SystemInfoArgs,
    ToggleDndArgs,
    TypeInAppArgs,
    GetActiveContextArgs,
)


class ToolRegistry:
    """Validates tool execution requests against strict schemas and checks risk levels."""

    # High-impact tools that require visual consent / confirmation before running
    HIGH_IMPACT_TOOLS: set[str] = {
        "close_window",
        "delete_focused_item",
        "submit_focused_form",
        "run_script",
    }

    def __init__(self) -> None:
        self._schema_map: Dict[str, Type[BaseModel]] = {
            "inspect_active_ui": InspectUIArgs,
            "open_application": OpenAppArgs,
            "open_file_or_folder": OpenFileOrFolderArgs,
            "open_command_prompt": OpenCommandPromptArgs,
            "open_website": OpenWebsiteArgs,
            "search_web_in_browser": SearchWebArgs,
            "focus_window": FocusWindowArgs,
            "arrange_windows": ArrangeWindowsArgs,
            "adjust_system_volume": AdjustVolumeArgs,
            "click_ui_element": ClickUIElementArgs,
            "type_in_focused_app": TypeInAppArgs,
            "press_shortcut": PressShortcutArgs,
            "run_script": RunScriptArgs,
            "media_control": MediaControlArgs,
            "system_info": SystemInfoArgs,
            "get_clipboard_text": GetClipboardArgs,
            "set_clipboard_text": SetClipboardArgs,
            "get_active_context": GetActiveContextArgs,
            "search_knowledge_base": SearchKnowledgeBaseArgs,
            "run_macro": RunMacroArgs,
            "open_spotify_search": OpenSpotifySearchArgs,
            "play_spotify_song": PlaySpotifySongArgs,
            "toggle_dnd": ToggleDndArgs,
            "list_plugins": ListPluginsArgs,
            "close_window": CloseWindowArgs,
            "delete_focused_item": DeleteFocusedItemArgs,
            "submit_focused_form": SubmitFocusedFormArgs,
            "analyze_screen": AnalyzeScreenArgs,
            "list_serial_ports": ListSerialPortsArgs,
            "lookup_pinout": LookupPinoutArgs,
            "get_repo_status": GetRepoStatusArgs,
        }

    def is_known_tool(self, name: str) -> bool:
        """Check if tool name is registered."""
        return name in self._schema_map

    def register_tool(self, name: str, schema_cls: Type[BaseModel], is_high_impact: bool = False) -> None:
        """Dynamically register an external or plugin tool schema."""
        self._schema_map[name] = schema_cls
        if is_high_impact:
            self.HIGH_IMPACT_TOOLS.add(name)

    def is_high_impact(self, name: str) -> bool:
        """Check if tool has potential for data loss or external side-effects."""
        return name in self.HIGH_IMPACT_TOOLS

    def validate_tool_call(self, name: str, raw_args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], Optional[str]]:
        """Validate raw arguments using Pydantic.

        Returns:
            (is_valid, validated_dict, error_string_if_invalid)
        """
        model_cls = self._schema_map.get(name)
        if not model_cls:
            return False, {}, f"Unknown tool: '{name}'"

        try:
            validated_obj = model_cls.model_validate(raw_args or {})
            return True, validated_obj.model_dump(), None
        except ValidationError as val_err:
            return False, {}, f"Tool argument validation error for '{name}': {val_err.errors()}"
        except Exception as exc:
            return False, {}, f"Validation failure for '{name}': {exc}"


_INSTANCE: Optional[ToolRegistry] = None


def get_tool_registry() -> ToolRegistry:
    """Get the singleton ToolRegistry instance."""
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = ToolRegistry()
    return _INSTANCE
