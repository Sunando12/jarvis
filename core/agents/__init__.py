"""Specialized agents and runtime-backed dispatcher."""
from core.agents.base import AgentResult, BaseAgent
from core.agents.dispatcher import AgentDispatcher
from core.agents.specialized import (
    CodingAgent,
    ComputerInteractionAgent,
    HardwareAgent,
    PlanningAgent,
    ResearchAgent,
    SystemsAgent,
    VerificationAgent,
)

__all__ = [
    "AgentDispatcher",
    "AgentResult",
    "BaseAgent",
    "CodingAgent",
    "ComputerInteractionAgent",
    "HardwareAgent",
    "PlanningAgent",
    "ResearchAgent",
    "SystemsAgent",
    "VerificationAgent",
]
