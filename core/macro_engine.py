"""Quick Macros, Scheduled Routines & Timer Engine for J.A.R.V.I.S.

Provides named multi-step macro execution, routine sequencing, and asynchronous timers.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple


@dataclass
class MacroStep:
    action: str
    arguments: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Macro:
    name: str
    description: str
    steps: List[MacroStep]


class MacroEngine:
    """Manages preset and user-defined multi-step workflow macros."""

    def __init__(self) -> None:
        self._macros: Dict[str, Macro] = {}
        self._active_timers: List[threading.Timer] = []
        self._init_defaults()

    def _init_defaults(self) -> None:
        """Register built-in productivity and workflow macros."""
        self.register(
            name="dev",
            description="Launch coding mode and open command prompt for development work",
            steps=[
                ("open_command_prompt", {}),
            ],
        )
        self.register(
            name="focus",
            description="Engage focus mode, silence notifications, and set Do-Not-Disturb",
            steps=[
                ("toggle_dnd", {"enabled": True}),
            ],
        )
        self.register(
            name="syscheck",
            description="Run full hardware telemetry inspection across CPU, RAM, and GPU",
            steps=[
                ("system_info", {}),
            ],
        )
        self.register(
            name="clean",
            description="Restore default operating mode and turn off Do-Not-Disturb",
            steps=[
                ("toggle_dnd", {"enabled": False}),
            ],
        )

    def register(
        self,
        name: str,
        description: str,
        steps: List[Tuple[str, Dict[str, Any]]],
    ) -> None:
        """Register a named macro with ordered action steps."""
        macro_steps = [MacroStep(action=act, arguments=args) for act, args in steps]
        self._macros[name.strip().lower()] = Macro(
            name=name.strip().lower(),
            description=description,
            steps=macro_steps,
        )

    def get_macro(self, name: str) -> Optional[Macro]:
        """Fetch a macro by name (case-insensitive)."""
        return self._macros.get(name.strip().lower())

    def list_macros(self) -> Dict[str, str]:
        """Return all available macros with their descriptions."""
        return {m.name: m.description for m in self._macros.values()}

    def schedule_timer(
        self,
        delay_seconds: float,
        label: str,
        callback: Callable[[str], None],
    ) -> threading.Timer:
        """Start a non-blocking background timer that alerts upon completion."""
        def _on_time() -> None:
            callback(label)

        t = threading.Timer(delay_seconds, _on_time)
        t.daemon = True
        self._active_timers = [tm for tm in self._active_timers if tm.is_alive()]
        self._active_timers.append(t)
        t.start()
        return t

    def cancel_all_timers(self) -> None:
        """Cancel all pending active timers."""
        for t in self._active_timers:
            try:
                t.cancel()
            except Exception:
                pass
        self._active_timers.clear()


# Global singleton instance
MACRO_ENGINE = MacroEngine()
