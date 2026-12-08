"""Base plugin interface for extensible J.A.R.V.I.S. skills and tools."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, List, Tuple, Type
from pydantic import BaseModel

from gui_controller import ActionResult


class BasePlugin(ABC):
    """Abstract base class that all J.A.R.V.I.S. external plugins implement."""

    name: str = "base_plugin"
    description: str = "Base plugin description"
    version: str = "1.0.0"

    def __init__(self, log_callback: Callable[[str], None] = lambda _: None) -> None:
        self.log = log_callback

    def get_tools(self) -> List[Tuple[str, Type[BaseModel], Callable[..., ActionResult], bool]]:
        """Return list of tools provided by this plugin.

        Format of each tuple:
            (tool_name, pydantic_schema_cls, execution_callable, is_high_impact)
        """
        return []

    def get_intent_patterns(self) -> List[Tuple[str, str, float, str, Dict[str, Any]]]:
        """Return dynamic regex routing patterns for fast heuristic routing.

        Format of each tuple:
            (regex_pattern, intent_name, confidence, tool_name, default_args)
        """
        return []
