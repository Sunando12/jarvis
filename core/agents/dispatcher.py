"""AgentDispatcher: routes goals to specialized agents and executes them via shared AgentRuntime."""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from core.agents.base import AgentResult, BaseAgent
from core.agents.specialized import (
    CodingAgent,
    ComputerInteractionAgent,
    HardwareAgent,
    PlanningAgent,
    ResearchAgent,
    SystemsAgent,
    VerificationAgent,
)
from core.research.engine import ResearchEngine
from core.runtime.executor import AgentRuntime, CancellationToken, TaskHandle
from core.runtime.models import AgentRole, RetryPolicy, TaskSpec
from core.security.policy import SecurityPolicyEngine
from tools.registry import ToolRegistry


class AgentDispatcher:
    """Registry and runtime-backed dispatcher for all 7 specialized J.A.R.V.I.S. agents."""

    _INTENT_ROLE_MAP: Dict[str, AgentRole] = {
        "research": AgentRole.RESEARCH,
        "investigate": AgentRole.RESEARCH,
        "search_knowledge_base": AgentRole.CODING,
        "get_repo_status": AgentRole.CODING,
        "system_info": AgentRole.SYSTEMS,
        "list_serial_ports": AgentRole.HARDWARE,
        "lookup_pinout": AgentRole.HARDWARE,
    }

    def __init__(
        self,
        runtime: Optional[AgentRuntime] = None,
        security_policy: Optional[SecurityPolicyEngine] = None,
        confirm_cb: Optional[Callable[[str], bool]] = None,
        gui_executor: Optional[Callable[[str, Dict[str, Any]], Any]] = None,
        research_engine: Optional[ResearchEngine] = None,
        tool_registry: Optional[ToolRegistry] = None,
    ) -> None:
        self.runtime = runtime or AgentRuntime()
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)
        self._agents: Dict[AgentRole, BaseAgent] = {
            AgentRole.RESEARCH: ResearchAgent(engine=research_engine, security_policy=self.security_policy),
            AgentRole.CODING: CodingAgent(security_policy=self.security_policy),
            AgentRole.SYSTEMS: SystemsAgent(security_policy=self.security_policy),
            AgentRole.HARDWARE: HardwareAgent(
                security_policy=self.security_policy,
                confirm_cb=confirm_cb,
                tool_registry=tool_registry,
            ),
            AgentRole.COMPUTER_INTERACTION: ComputerInteractionAgent(
                gui_executor=gui_executor,
                security_policy=self.security_policy,
                confirm_cb=confirm_cb,
                tool_registry=tool_registry,
            ),
            AgentRole.PLANNING: PlanningAgent(security_policy=self.security_policy, confirm_cb=confirm_cb),
            AgentRole.VERIFICATION: VerificationAgent(security_policy=self.security_policy),
        }

    def register_agent(self, agent: BaseAgent) -> None:
        self._agents[agent.role] = agent

    def get_agent(self, role: AgentRole) -> BaseAgent:
        return self._agents[role]

    def role_for_intent(self, intent_name: str) -> Optional[AgentRole]:
        return self._INTENT_ROLE_MAP.get(intent_name)

    def dispatch(
        self,
        role: AgentRole,
        goal: str,
        *,
        context: Optional[Dict[str, Any]] = None,
        priority: int = 50,
        timeout_s: float = 60.0,
        retry_policy: Optional[RetryPolicy] = None,
        parent_token: Optional[CancellationToken] = None,
        correlation_id: Optional[str] = None,
    ) -> TaskHandle:
        agent = self._agents[role]
        spec = TaskSpec(
            name=f"{agent.name}:{goal[:48]}",
            agent_role=role,
            priority=priority,
            timeout_s=timeout_s,
            retry_policy=retry_policy or RetryPolicy(max_attempts=1),
            payload={"goal": goal},
            **({"correlation_id": correlation_id} if correlation_id else {}),
        )
        return self.runtime.submit(
            spec,
            lambda ctx: agent.execute(goal, context=context, runtime_ctx=ctx),
            parent_token=parent_token,
        )

    def run_sync(
        self,
        role: AgentRole,
        goal: str,
        *,
        context: Optional[Dict[str, Any]] = None,
        timeout_s: float = 30.0,
        correlation_id: Optional[str] = None,
    ) -> AgentResult:
        handle = self.dispatch(
            role,
            goal,
            context=context,
            timeout_s=timeout_s,
            correlation_id=correlation_id,
        )
        rec = handle.wait(timeout=timeout_s + 1.0)
        if isinstance(rec.result, AgentResult):
            return rec.result
        return AgentResult(
            ok=False,
            role=role,
            summary=rec.error or f"Agent {role.value} finished with state {rec.state.value}",
            uncertainties=[rec.error or "No AgentResult produced"],
        )
