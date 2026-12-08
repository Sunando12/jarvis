"""Context-aware assistant modes for J.A.R.V.I.S.

Provides switchable operational modes (default, coding, focus, hardware)
that adapt prompt guidelines, model tier preferences, and allowed toolsets.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Optional, Set


class ModeType(str, Enum):
    DEFAULT = "default"
    CHAT = "chat"
    CODING = "coding"
    FOCUS = "focus"
    HARDWARE = "hardware"


@dataclass(frozen=True)
class ModeConfig:
    name: str
    description: str
    preferred_tier: str  # "fast" or "heavy"
    prompt_addon: str
    allowed_tools: Optional[Set[str]] = None  # None means all tools allowed


_MODES: Dict[str, ModeConfig] = {
    ModeType.DEFAULT.value: ModeConfig(
        name="default",
        description="Balanced everyday Windows assistant mode.",
        preferred_tier="fast",
        prompt_addon="Assist with Windows tasks, app control, searches, and questions smoothly and concisely.",
        allowed_tools=None,
    ),
    ModeType.CHAT.value: ModeConfig(
        name="chat",
        description="Conversational companion mode with witty persona and desktop tools restricted.",
        preferred_tier="fast",
        prompt_addon=(
            "Engage in lively, witty, composed conversation. Keep responses spoken-word friendly. "
            "Do not execute desktop automation tools."
        ),
        allowed_tools=set(),
    ),
    ModeType.CODING.value: ModeConfig(
        name="coding",
        description="Deep programming, script analysis, and code generation mode.",
        preferred_tier="heavy",
        prompt_addon=(
            "Focus on programming, software design, script review, and debugging. "
            "Write clean, idiomatic code with type annotations and concise docstrings."
        ),
        allowed_tools=None,
    ),
    ModeType.FOCUS.value: ModeConfig(
        name="focus",
        description="Distraction-free mode with minimal speech and notifications.",
        preferred_tier="fast",
        prompt_addon=(
            "Keep verbal and text responses exceptionally brief (one short sentence maximum). "
            "Execute actions silently and directly without unsolicited commentary."
        ),
        allowed_tools=None,
    ),
    ModeType.HARDWARE.value: ModeConfig(
        name="hardware",
        description="System monitoring, window organization, and machine status mode.",
        preferred_tier="fast",
        prompt_addon="Prioritize system status inspection, window management, and active desktop telemetry.",
        allowed_tools={
            "inspect_active_ui",
            "arrange_windows",
            "focus_window",
            "adjust_system_volume",
            "open_application",
            "media_control",
            "system_info",
            "get_active_context",
        },
    ),
}


class ModeManager:
    """Manages active operational mode and provides context adjustments."""

    def __init__(self, initial_mode: str = ModeType.DEFAULT.value) -> None:
        self._current_mode = initial_mode.lower() if initial_mode.lower() in _MODES else ModeType.DEFAULT.value

    @property
    def current_mode(self) -> str:
        return self._current_mode

    def get_config(self) -> ModeConfig:
        return _MODES[self._current_mode]

    def set_mode(self, mode_name: str) -> bool:
        """Switch active mode. Returns True if valid mode, False otherwise."""
        normalized = mode_name.lower().strip()
        if normalized in _MODES:
            self._current_mode = normalized
            return True
        return False

    def is_tool_allowed(self, tool_name: str) -> bool:
        """Check if a tool is permitted under the active mode."""
        allowed = _MODES[self._current_mode].allowed_tools
        if allowed is None:
            return True
        return tool_name in allowed

    def available_modes(self) -> list[str]:
        return list(_MODES.keys())
