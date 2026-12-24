"""Shared core data contracts decoupled from GUI and platform automation."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict


@dataclass
class ActionResult:
    """Standardized result payload returned by tools, agents, and plugins."""
    ok: bool
    message: str
    data: Dict[str, Any] = field(default_factory=dict)
