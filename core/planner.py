"""Structured Plan-Before-Act Planner for Multi-Step J.A.R.V.I.S. Requests.

Breaks complex or chained tasks into a validated sequence of steps with
precondition checks, step-by-step progress tracking, and intermediate error handling.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class StepStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class PlanStep:
    step_id: int
    description: str
    tool_name: Optional[str] = None
    tool_args: Dict[str, Any] = field(default_factory=dict)
    tool_hint: Optional[str] = None
    prerequisites: List[str] = field(default_factory=list)
    preconditions: List[str] = field(default_factory=list)
    status: StepStatus = StepStatus.PENDING
    result_message: Optional[str] = None


@dataclass
class TaskPlan:
    goal: str
    steps: List[PlanStep] = field(default_factory=list)
    is_multi_step: bool = False

    @property
    def summary(self) -> str:
        return self.goal

    @property
    def total_steps(self) -> int:
        return len(self.steps)

    @property
    def completed_steps(self) -> int:
        return sum(1 for s in self.steps if s.status == StepStatus.COMPLETED)

    @property
    def is_complete(self) -> bool:
        return self.total_steps > 0 and all(s.status in (StepStatus.COMPLETED, StepStatus.SKIPPED) for s in self.steps)

    def next_pending_step(self) -> Optional[PlanStep]:
        for step in self.steps:
            if step.status == StepStatus.PENDING:
                return step
        return None

    def format_plan_summary(self) -> str:
        """Produce a clean human-readable plan summary for HUD timeline & speech."""
        lines = [f"Plan for: '{self.goal}' ({self.total_steps} steps)"]
        for s in self.steps:
            icon = "✓" if s.status == StepStatus.COMPLETED else ("✗" if s.status == StepStatus.FAILED else "○")
            lines.append(f"  {icon} Step {s.step_id}: {s.description}")
        return "\n".join(lines)


class TaskPlanner:
    """Decomposes complex requests into verified, structured plans before execution."""

    CHAINED_SEPARATORS = re.compile(
        r"\b(?:and then|then|after that|next|followed by|first|finally|and also|as well as)\b|;|\band\b",
        re.IGNORECASE,
    )

    def is_complex_request(self, text: str) -> bool:
        """Heuristically identify requests with multiple chained actions or complex workflows."""
        cleaned = text.strip()
        parts = [p.strip() for p in self.CHAINED_SEPARATORS.split(cleaned) if len(p.strip()) > 3]
        if len(parts) >= 2:
            return True
        if any(w in cleaned.lower() for w in ("steps", "workflow", "plan", "debug and fix", "create and run", "test and open")):
            return True
        return False

    def create_plan(self, goal: str) -> TaskPlan:
        """Construct a structured plan from a multi-clause or complex request."""
        raw_parts = [p.strip() for p in self.CHAINED_SEPARATORS.split(goal) if p.strip()]
        if len(raw_parts) <= 1:
            # Single-step task
            step = PlanStep(
                step_id=1,
                description=goal.strip(),
                status=StepStatus.PENDING,
            )
            return TaskPlan(goal=goal, steps=[step], is_multi_step=False)

        steps: List[PlanStep] = []
        for i, part in enumerate(raw_parts, start=1):
            clean_part = re.sub(r"^(?:first|next|then|finally|and then|after that|and also)\s+", "", part, flags=re.IGNORECASE).strip()
            step = PlanStep(
                step_id=i,
                description=clean_part,
                status=StepStatus.PENDING,
            )
            steps.append(step)

        return TaskPlan(goal=goal, steps=steps, is_multi_step=True)

    def check_prerequisites(self, step: PlanStep) -> bool:
        """Check whether standard binaries or required tools for a step exist."""
        prereqs = step.prerequisites or step.preconditions
        for p in prereqs:
            if p.endswith(".exe"):
                import shutil
                if not shutil.which(p):
                    return False
        return True

    def format_progress(self, plan: TaskPlan) -> str:
        """Produce a formatted view of current plan step progression."""
        lines = []
        for s in plan.steps:
            st = s.status.value.upper() if hasattr(s.status, "value") else str(s.status).upper()
            lines.append(f"[{st}] Step {s.step_id}: {s.description}")
        return "\n".join(lines)

    def verify_preconditions(self, step: PlanStep, available_tools: set[str]) -> Tuple[bool, Optional[str]]:
        """Verify that step tools and prerequisites exist prior to execution."""
        if step.tool_name and step.tool_name not in available_tools:
            return False, f"Prerequisite failed: tool '{step.tool_name}' is not registered."
        return True, None
