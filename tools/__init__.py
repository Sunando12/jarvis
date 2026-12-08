"""Structured tools package for J.A.R.V.I.S."""
from tools.registry import ToolRegistry, get_tool_registry
from tools.schemas import (
    AdjustVolumeArgs,
    ArrangeWindowsArgs,
    ClickUIElementArgs,
    CloseWindowArgs,
    DeleteFocusedItemArgs,
    FocusWindowArgs,
    OpenAppArgs,
    OpenWebsiteArgs,
    PressShortcutArgs,
    RunScriptArgs,
    SearchWebArgs,
    SubmitFocusedFormArgs,
    TypeInAppArgs,
)

__all__ = [
    "ToolRegistry",
    "get_tool_registry",
    "OpenAppArgs",
    "OpenWebsiteArgs",
    "SearchWebArgs",
    "FocusWindowArgs",
    "ArrangeWindowsArgs",
    "AdjustVolumeArgs",
    "ClickUIElementArgs",
    "TypeInAppArgs",
    "PressShortcutArgs",
    "RunScriptArgs",
    "CloseWindowArgs",
    "DeleteFocusedItemArgs",
    "SubmitFocusedFormArgs",
]
