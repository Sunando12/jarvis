"""Base contract for specialized J.A.R.V.I.S. agents."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from core.runtime.executor import TaskContext
from core.runtime.models import AgentRole


@dataclass
class AgentResult:
    ok: bool
    role: AgentRole
    summary: str
    data: Dict[str, Any] = field(default_factory=dict)
    verified_facts: List[str] = field(default_factory=list)
    inferences: List[str] = field(default_factory=list)
    uncertainties: List[str] = field(default_factory=list)


class BaseAgent(ABC):
    """Abstract base class for single-responsibility specialized agents."""

    role: AgentRole
    name: str
    description: str
    allowed_tools: Optional[Set[str]] = None

    @abstractmethod
    def execute(
        self,
        goal: str,
        context: Optional[Dict[str, Any]] = None,
        runtime_ctx: Optional[TaskContext] = None,
    ) -> AgentResult:
        raise NotImplementedError
