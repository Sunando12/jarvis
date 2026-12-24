"""Seven specialized agents with centralized security, runtime checkpoints, and memory access."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from core.agents.base import AgentResult, BaseAgent
from core.grounding import GroundingVerifier
from core.knowledge_search import KnowledgeSearchEngine
from core.planner import StepStatus, TaskPlanner
from core.research.engine import ResearchEngine
from core.runtime.executor import TaskContext
from core.runtime.models import AgentRole
from core.security.policy import SecurityPolicyEngine
from tools.registry import ToolRegistry


def _corr_id(runtime_ctx: Optional[TaskContext], context: Optional[Dict[str, Any]]) -> Optional[str]:
    if runtime_ctx is not None:
        return runtime_ctx.correlation_id
    if context and context.get("correlation_id"):
        return str(context["correlation_id"])
    return None


class ResearchAgent(BaseAgent):
    role = AgentRole.RESEARCH
    name = "ResearchAgent"
    description = "Multi-source evidence gathering, conflict comparison, and provenance-tracked synthesis."
    allowed_tools = {"search_knowledge_base", "web_search", "fetch_page"}

    def __init__(
        self,
        engine: Optional[ResearchEngine] = None,
        security_policy: Optional[SecurityPolicyEngine] = None,
    ) -> None:
        self.engine = engine or ResearchEngine()
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)

    def execute(self, goal: str, context: Optional[Dict[str, Any]] = None, runtime_ctx: Optional[TaskContext] = None) -> AgentResult:
        if runtime_ctx:
            runtime_ctx.check_cancelled()
            runtime_ctx.checkpoint(1, {"phase": "investigating", "query": goal})
        corr_id = _corr_id(runtime_ctx, context)
        decision = self.security_policy.evaluate_tool(
            "search_knowledge_base",
            {"query": goal},
            actor="research_agent",
            mode_allowed=True,
            correlation_id=corr_id,
        )
        if not decision.allowed:
            return AgentResult(ok=False, role=self.role, summary=decision.reason)

        report = self.engine.investigate(goal)
        if runtime_ctx and runtime_ctx.memory is not None and hasattr(runtime_ctx.memory, "record"):
            try:
                runtime_ctx.memory.record(
                    "research",
                    report.summary,
                    memory_type="episodic",
                    source="research_agent",
                    correlation_id=corr_id or "",
                    sources=len(report.sources),
                )
            except Exception:
                pass
        if runtime_ctx:
            runtime_ctx.checkpoint(2, {"phase": "synthesized", "sources": len(report.sources)})

        return AgentResult(
            ok=len(report.sources) > 0,
            role=self.role,
            summary=report.summary,
            data={
                "markdown": report.to_markdown(),
                "citations": report.get_citations(),
                "source_count": len(report.sources),
                "conflicts": len(report.conflicts),
            },
            verified_facts=report.verified_facts,
            inferences=report.inferences,
            uncertainties=report.uncertainties,
        )


class CodingAgent(BaseAgent):
    role = AgentRole.CODING
    name = "CodingAgent"
    description = "Deterministic codebase search, Git status inspection, and code/debugging tasks."
    allowed_tools = {"search_knowledge_base", "get_repo_status", "run_script"}

    def __init__(
        self,
        knowledge: Optional[KnowledgeSearchEngine] = None,
        security_policy: Optional[SecurityPolicyEngine] = None,
    ) -> None:
        self.knowledge = knowledge or KnowledgeSearchEngine()
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)

    def execute(self, goal: str, context: Optional[Dict[str, Any]] = None, runtime_ctx: Optional[TaskContext] = None) -> AgentResult:
        if runtime_ctx:
            runtime_ctx.check_cancelled()
            runtime_ctx.checkpoint(1, {"phase": "code_search", "query": goal})
        ctx = context or {}
        corr_id = _corr_id(runtime_ctx, ctx)
        repo_path = str(ctx.get("repo_path", "."))

        decision = self.security_policy.evaluate_tool(
            "get_repo_status",
            {"repo_path": repo_path},
            actor="coding_agent",
            mode_allowed=True,
            correlation_id=corr_id,
        )
        if not decision.allowed:
            return AgentResult(ok=False, role=self.role, summary=decision.reason)

        hits = self.knowledge.search(goal, target_dir=repo_path, max_results=5)
        verified = [f"{h['file']}:{h['line']} -> {h['snippet']}" for h in hits]

        from sentinel.repo_sentinel import get_repo_sentinel
        repo_res = get_repo_sentinel().get_repo_status(repo_path)
        if repo_res.ok:
            verified.append(f"Git status: branch={repo_res.data.get('branch', 'N/A')}")

        summary = self.knowledge.format_results(hits, goal)
        return AgentResult(
            ok=True,
            role=self.role,
            summary=summary,
            data={"matches": hits, "repo": repo_res.data},
            verified_facts=verified,
        )


class SystemsAgent(BaseAgent):
    role = AgentRole.SYSTEMS
    name = "SystemsAgent"
    description = "OS, CPU, RAM, GPU, disk, and process diagnostics via live hardware telemetry."
    allowed_tools = {"system_info"}

    def __init__(self, security_policy: Optional[SecurityPolicyEngine] = None) -> None:
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)

    def execute(self, goal: str, context: Optional[Dict[str, Any]] = None, runtime_ctx: Optional[TaskContext] = None) -> AgentResult:
        if runtime_ctx:
            runtime_ctx.check_cancelled()
            runtime_ctx.checkpoint(1, {"phase": "telemetry_snapshot"})
        corr_id = _corr_id(runtime_ctx, context)
        decision = self.security_policy.evaluate_tool(
            "system_info",
            {},
            actor="systems_agent",
            mode_allowed=True,
            correlation_id=corr_id,
        )
        if not decision.allowed:
            return AgentResult(ok=False, role=self.role, summary=decision.reason)

        from core.hardware_monitor import get_hardware_monitor
        mon = get_hardware_monitor()
        snap = mon.get_snapshot()
        summary = mon.format_voice_summary()
        facts = [
            f"CPU: {snap.cpu.name} ({snap.cpu.load_percent:.1f}% load)",
            f"RAM: {snap.ram.used_gb:.1f}/{snap.ram.total_gb:.1f} GB ({snap.ram.used_percent:.0f}%)",
        ]
        if snap.gpu.is_nvidia:
            facts.append(f"GPU: {snap.gpu.name} ({snap.gpu.core_util_percent:.0f}% load, VRAM {snap.gpu.vram_used_gb:.1f}/{snap.gpu.vram_total_gb:.1f} GB)")
        return AgentResult(
            ok=True,
            role=self.role,
            summary=summary,
            data={"cpu_load": snap.cpu.load_percent, "ram_percent": snap.ram.used_percent, "gpu": snap.gpu.name},
            verified_facts=facts,
        )


class HardwareAgent(BaseAgent):
    role = AgentRole.HARDWARE
    name = "HardwareAgent"
    description = "Embedded engineering assistant for ESP32, Arduino, STM32, Pico, serial ports, and firmware."
    allowed_tools = {
        "list_serial_ports",
        "lookup_pinout",
        "explain_protocol",
        "analyze_firmware",
        "read_serial_snapshot",
        "create_hardware_workspace",
        "flash_firmware",
    }

    def __init__(
        self,
        security_policy: Optional[SecurityPolicyEngine] = None,
        confirm_cb: Optional[Callable[[str], bool]] = None,
        tool_registry: Optional[ToolRegistry] = None,
    ) -> None:
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)
        self.confirm_cb = confirm_cb or (lambda _prompt: False)
        self.tool_registry = tool_registry or ToolRegistry()

    def execute(self, goal: str, context: Optional[Dict[str, Any]] = None, runtime_ctx: Optional[TaskContext] = None) -> AgentResult:
        if runtime_ctx:
            runtime_ctx.check_cancelled()
            runtime_ctx.checkpoint(1, {"phase": "hardware_query", "goal": goal})
        ctx = context or {}
        corr_id = _corr_id(runtime_ctx, ctx)
        from hardware_lab.embedded_tools import get_hardware_lab
        lab = get_hardware_lab()

        explicit_tool = ctx.get("tool")
        if explicit_tool:
            tool = str(explicit_tool)
            args = dict(ctx.get("arguments", {}))
            if self.tool_registry.is_known_tool(tool):
                valid, validated_args, val_err = self.tool_registry.validate_tool_call(tool, args)
                if not valid:
                    return AgentResult(ok=False, role=self.role, summary=val_err or f"Invalid arguments for '{tool}'.")
                args = validated_args

            mode_allowed = (self.allowed_tools is None) or (tool in self.allowed_tools)
            decision = self.security_policy.evaluate_tool(
                tool,
                args,
                actor="hardware_agent",
                mode_allowed=mode_allowed,
                correlation_id=corr_id,
            )
            if not decision.allowed:
                return AgentResult(ok=False, role=self.role, summary=decision.reason)
            if decision.requires_confirmation and not self.security_policy.authorize_with_consent(
                decision,
                f"Hardware operation '{tool}({args})' requires confirmation.",
                self.confirm_cb,
                actor="hardware_agent",
                action_name=f"tool:{tool}",
                correlation_id=corr_id,
            ):
                return AgentResult(ok=False, role=self.role, summary=f"Hardware action '{tool}' declined.")

            dispatch_map = {
                "list_serial_ports": lambda: lab.list_serial_ports(),
                "lookup_pinout": lambda: lab.lookup_pinout(**args),
                "explain_protocol": lambda: lab.explain_protocol(**args),
                "analyze_firmware": lambda: lab.analyze_firmware(**args),
                "read_serial_snapshot": lambda: lab.read_serial_snapshot(**args),
                "create_hardware_workspace": lambda: lab.create_project_workspace(**args),
                "flash_firmware": lambda: lab.flash_firmware(**args, confirm_cb=self.confirm_cb),
            }
            fn = dispatch_map.get(tool)
            if fn is None:
                return AgentResult(ok=False, role=self.role, summary=f"Unsupported hardware tool '{tool}'.")
            res = fn()
            return AgentResult(ok=res.ok, role=self.role, summary=res.message, data=res.data, verified_facts=[res.message] if res.ok else [])

        lowered = goal.lower()
        for board in ("esp32", "esp8266", "arduino_uno", "arduino", "pico", "stm32"):
            if board in lowered:
                key = "arduino_uno" if board == "arduino" else ("raspberry_pi_pico" if board == "pico" else ("stm32_bluepill" if board == "stm32" else board))
                decision = self.security_policy.evaluate_tool(
                    "lookup_pinout",
                    {"board_or_chip": key},
                    actor="hardware_agent",
                    mode_allowed=True,
                    correlation_id=corr_id,
                )
                if not decision.allowed:
                    return AgentResult(ok=False, role=self.role, summary=decision.reason)
                res = lab.lookup_pinout(key)
                return AgentResult(ok=res.ok, role=self.role, summary=res.message, data=res.data, verified_facts=[res.message] if res.ok else [])

        decision = self.security_policy.evaluate_tool(
            "list_serial_ports",
            {},
            actor="hardware_agent",
            mode_allowed=True,
            correlation_id=corr_id,
        )
        if not decision.allowed:
            return AgentResult(ok=False, role=self.role, summary=decision.reason)
        ports_res = lab.list_serial_ports()
        return AgentResult(
            ok=ports_res.ok,
            role=self.role,
            summary=ports_res.message,
            data=ports_res.data,
            verified_facts=[ports_res.message],
        )


class ComputerInteractionAgent(BaseAgent):
    role = AgentRole.COMPUTER_INTERACTION
    name = "ComputerInteractionAgent"
    description = "Policy-gated desktop UI inspection, window management, and GUI automation."
    allowed_tools = {"inspect_active_ui", "focus_window", "arrange_windows", "open_application", "open_website"}

    def __init__(
        self,
        gui_executor: Optional[Callable[[str, Dict[str, Any]], Any]] = None,
        security_policy: Optional[SecurityPolicyEngine] = None,
        confirm_cb: Optional[Callable[[str], bool]] = None,
        tool_registry: Optional[ToolRegistry] = None,
    ) -> None:
        self.gui_executor = gui_executor
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)
        self.confirm_cb = confirm_cb or (lambda _prompt: False)
        self.tool_registry = tool_registry or ToolRegistry()

    def execute(self, goal: str, context: Optional[Dict[str, Any]] = None, runtime_ctx: Optional[TaskContext] = None) -> AgentResult:
        if runtime_ctx:
            runtime_ctx.check_cancelled()
            runtime_ctx.checkpoint(1, {"phase": "policy_check"})
        ctx = context or {}
        tool = str(ctx.get("tool", "inspect_active_ui"))
        args = dict(ctx.get("arguments", {}))
        corr_id = _corr_id(runtime_ctx, ctx)

        if self.tool_registry.is_known_tool(tool):
            valid, validated_args, val_err = self.tool_registry.validate_tool_call(tool, args)
            if not valid:
                return AgentResult(ok=False, role=self.role, summary=val_err or f"Invalid arguments for '{tool}'.")
            args = validated_args

        mode_allowed = (self.allowed_tools is None) or (tool in self.allowed_tools) or bool(ctx.get("allow_unlisted", False))
        decision = self.security_policy.evaluate_tool(
            tool,
            args,
            actor="computer_interaction_agent",
            mode_allowed=mode_allowed,
            correlation_id=corr_id,
        )
        if not decision.allowed:
            return AgentResult(ok=False, role=self.role, summary=decision.reason)

        if decision.requires_confirmation or (self.security_policy.sandbox_mode and self.tool_registry.is_high_impact(tool)):
            prompt = f"Confirm execution of high-impact action: {tool}({args})"
            if not self.security_policy.authorize_with_consent(
                decision,
                prompt,
                self.confirm_cb,
                actor="computer_interaction_agent",
                action_name=f"tool:{tool}",
                correlation_id=corr_id,
            ):
                return AgentResult(ok=False, role=self.role, summary=f"Action '{tool}' declined or requires confirmation.")

        if self.gui_executor is None:
            return AgentResult(
                ok=False,
                role=self.role,
                summary="No GUI executor attached to ComputerInteractionAgent.",
                uncertainties=["GUI controller not bound in current headless context."],
            )
        res = self.gui_executor(tool, args)
        return AgentResult(
            ok=bool(getattr(res, "ok", False)),
            role=self.role,
            summary=str(getattr(res, "message", "")),
            data=dict(getattr(res, "data", {}) or {}),
            verified_facts=[f"Executed {tool}: {getattr(res, 'message', '')}"] if getattr(res, "ok", False) else [],
        )


class PlanningAgent(BaseAgent):
    role = AgentRole.PLANNING
    name = "PlanningAgent"
    description = "Deterministic multi-step task decomposition, precondition checking, and step checkpointing."
    allowed_tools = None

    def __init__(
        self,
        planner: Optional[TaskPlanner] = None,
        step_runner: Optional[Callable[[str, Dict[str, Any]], bool]] = None,
        security_policy: Optional[SecurityPolicyEngine] = None,
        confirm_cb: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self.planner = planner or TaskPlanner()
        self.step_runner = step_runner
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)
        self.confirm_cb = confirm_cb or (lambda _prompt: False)

    def execute(self, goal: str, context: Optional[Dict[str, Any]] = None, runtime_ctx: Optional[TaskContext] = None) -> AgentResult:
        corr_id = _corr_id(runtime_ctx, context)
        plan = self.planner.create_plan(goal)
        for step in plan.steps:
            if runtime_ctx:
                runtime_ctx.check_cancelled()
                runtime_ctx.checkpoint(step.step_id, {"description": step.description, "status": "in_progress"})
            step.status = StepStatus.IN_PROGRESS
            if not self.planner.check_prerequisites(step):
                step.status = StepStatus.FAILED
                step.result_message = "Prerequisite missing"
                return AgentResult(
                    ok=False,
                    role=self.role,
                    summary=f"Plan aborted at step {step.step_id}: {step.description}",
                    data={"plan": plan.format_plan_summary()},
                )
            if self.step_runner and step.tool_name:
                decision = self.security_policy.evaluate_tool(
                    step.tool_name,
                    step.tool_args,
                    actor="planning_agent",
                    mode_allowed=True,
                    correlation_id=corr_id,
                )
                if not decision.allowed:
                    step.status = StepStatus.FAILED
                    return AgentResult(ok=False, role=self.role, summary=decision.reason)
                if decision.requires_confirmation and not self.security_policy.authorize_with_consent(
                    decision,
                    f"Plan step {step.step_id}: {step.tool_name}({step.tool_args})",
                    self.confirm_cb,
                    actor="planning_agent",
                    action_name=f"tool:{step.tool_name}",
                    correlation_id=corr_id,
                ):
                    step.status = StepStatus.FAILED
                    return AgentResult(ok=False, role=self.role, summary=f"Step {step.step_id} declined.")
                ok = self.step_runner(step.tool_name, step.tool_args)
                step.status = StepStatus.COMPLETED if ok else StepStatus.FAILED
                if not ok:
                    return AgentResult(
                        ok=False,
                        role=self.role,
                        summary=f"Step {step.step_id} failed: {step.description}",
                        data={"plan": plan.format_plan_summary()},
                    )
            else:
                step.status = StepStatus.COMPLETED

        if runtime_ctx and runtime_ctx.memory is not None and hasattr(runtime_ctx.memory, "record_procedural") and plan.is_multi_step:
            try:
                runtime_ctx.memory.record_procedural(
                    f"plan:{goal[:40]}",
                    [s.description for s in plan.steps],
                    source="planning_agent",
                    correlation_id=corr_id or "",
                )
            except Exception:
                pass

        return AgentResult(
            ok=True,
            role=self.role,
            summary=plan.format_plan_summary(),
            data={"total_steps": plan.total_steps, "completed_steps": plan.completed_steps},
            verified_facts=[f"Completed {plan.completed_steps}/{plan.total_steps} planned steps."],
        )


class VerificationAgent(BaseAgent):
    role = AgentRole.VERIFICATION
    name = "VerificationAgent"
    description = "Cross-checks claims and tool outputs against observed evidence, memory, and UI state."
    allowed_tools = {"inspect_active_ui"}

    def __init__(
        self,
        verifier: Optional[GroundingVerifier] = None,
        security_policy: Optional[SecurityPolicyEngine] = None,
    ) -> None:
        self.verifier = verifier or GroundingVerifier()
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)

    def execute(self, goal: str, context: Optional[Dict[str, Any]] = None, runtime_ctx: Optional[TaskContext] = None) -> AgentResult:
        if runtime_ctx:
            runtime_ctx.check_cancelled()
            runtime_ctx.checkpoint(1, {"phase": "verifying"})
        ctx = context or {}
        evidence = list(ctx.get("evidence", []))
        if not evidence and runtime_ctx and runtime_ctx.memory is not None and hasattr(runtime_ctx.memory, "retrieve_semantic_context"):
            try:
                recs = runtime_ctx.memory.retrieve_semantic_context(goal, top_k=3)
                evidence = [r.text for r in recs]
            except Exception:
                evidence = []
        report = self.verifier.verify_factual_claim(claim=goal, evidence=evidence)
        return AgentResult(
            ok=report.is_grounded,
            role=self.role,
            summary=report.calibrated_response,
            data={"confidence": report.confidence, "is_grounded": report.is_grounded},
            verified_facts=report.verified_facts,
            uncertainties=report.unverified_claims,
        )
