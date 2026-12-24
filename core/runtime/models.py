"""Core data models for the J.A.R.V.I.S. durable agent runtime."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class AgentRole(str, Enum):
    RESEARCH = "research"
    CODING = "coding"
    SYSTEMS = "systems"
    HARDWARE = "hardware"
    COMPUTER_INTERACTION = "computer_interaction"
    PLANNING = "planning"
    VERIFICATION = "verification"


class TaskState(str, Enum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    RETRYING = "retrying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"

    @property
    def is_terminal(self) -> bool:
        return self in {
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.CANCELLED,
            TaskState.TIMED_OUT,
        }


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    base_delay_s: float = 0.25
    backoff_multiplier: float = 2.0
    max_delay_s: float = 10.0

    def compute_delay(self, attempt: int) -> float:
        if attempt <= 1:
            return 0.0
        delay = self.base_delay_s * (self.backoff_multiplier ** (attempt - 2))
        return min(self.max_delay_s, delay)


@dataclass
class TaskCheckpoint:
    task_id: str
    step_index: int
    state: TaskState
    payload: Dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)


@dataclass
class TaskSpec:
    name: str
    agent_role: AgentRole = AgentRole.SYSTEMS
    priority: int = 50  # Lower = higher priority (0=critical, 50=normal, 100=background)
    timeout_s: float = 120.0
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    payload: Dict[str, Any] = field(default_factory=dict)
    correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])


@dataclass
class TaskRecord:
    task_id: str
    name: str
    agent_role: AgentRole
    state: TaskState
    priority: int
    correlation_id: str
    attempt: int = 0
    max_attempts: int = 1
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    result: Any = None
    error: Optional[str] = None
