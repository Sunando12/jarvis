"""Tests for durable AgentRuntime, SecurityPolicyEngine, AuditLog, and Telemetry."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import pytest

from core.runtime import (
    AgentRole,
    AgentRuntime,
    CancellationToken,
    CheckpointStore,
    RetryPolicy,
    TaskRecord,
    TaskSpec,
    TaskState,
)
from core.security import (
    RiskLevel,
    SandboxedSubprocessRunner,
    SecurityAuditLog,
    SecurityPolicyEngine,
    redact_secrets,
)
from core.telemetry import ErrorCategory, StageProfiler, classify_error
from tools.registry import ToolRegistry


@pytest.mark.integration
class TestAgentRuntime(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "checkpoints.sqlite3"
        self.store = CheckpointStore(self.db_path)
        self.runtime = AgentRuntime(max_workers=2, checkpoint_store=self.store)
        self.runtime.start()

    def tearDown(self) -> None:
        self.runtime.shutdown(wait=True)
        self.store.close()
        self._tmp.cleanup()

    def test_task_completion_and_checkpoints(self) -> None:
        def handler(ctx):
            ctx.checkpoint(1, {"stage": "step_1"})
            ctx.check_cancelled()
            ctx.checkpoint(2, {"stage": "step_2"})
            return {"status": "ok", "value": 42}

        spec = TaskSpec(name="compute", agent_role=AgentRole.CODING, priority=10)
        handle = self.runtime.submit(spec, handler)
        rec = handle.wait(timeout=5.0)
        self.assertEqual(rec.state, TaskState.COMPLETED)
        self.assertEqual(rec.result["value"], 42)

        loaded = self.store.load_task(spec.task_id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.state, TaskState.COMPLETED)
        cp = self.store.get_latest_checkpoint(spec.task_id)
        self.assertIsNotNone(cp)
        self.assertEqual(cp.state, TaskState.COMPLETED)

    def test_retry_policy_recovers_transient_failure(self) -> None:
        attempts = {"count": 0}

        def flaky(ctx):
            attempts["count"] += 1
            if attempts["count"] < 2:
                raise RuntimeError("transient glitch")
            return "recovered"

        spec = TaskSpec(
            name="flaky_task",
            retry_policy=RetryPolicy(max_attempts=3, base_delay_s=0.05),
        )
        rec = self.runtime.submit(spec, flaky).wait(timeout=5.0)
        self.assertEqual(rec.state, TaskState.COMPLETED)
        self.assertEqual(rec.attempt, 2)
        self.assertEqual(rec.result, "recovered")

    def test_timeout_enforcement(self) -> None:
        def slow_task(ctx):
            time.sleep(0.6)
            return "late"

        spec = TaskSpec(name="slow_task", timeout_s=0.1)
        rec = self.runtime.submit(spec, slow_task).wait(timeout=5.0)
        self.assertEqual(rec.state, TaskState.TIMED_OUT)

    def test_hierarchical_cancellation_propagation(self) -> None:
        parent = CancellationToken()
        child = parent.child()
        started = threading.Event()

        def cancellable(ctx):
            started.set()
            while not ctx.token.is_cancelled():
                time.sleep(0.02)
            ctx.check_cancelled()

        spec = TaskSpec(name="cancel_me", timeout_s=5.0)
        handle = self.runtime.submit(spec, cancellable, parent_token=parent)
        self.assertTrue(started.wait(timeout=2.0))
        parent.cancel()
        self.assertTrue(child.is_cancelled())
        rec = handle.wait(timeout=5.0)
        self.assertEqual(rec.state, TaskState.CANCELLED)

    def test_crash_recovery_lists_incomplete_tasks(self) -> None:
        orphan = TaskRecord(
            task_id="orphan-1",
            name="interrupted_job",
            agent_role=AgentRole.RESEARCH,
            state=TaskState.RUNNING,
            priority=5,
            correlation_id="corr-1",
        )
        self.store.save_task(orphan)
        recoverable = self.runtime.recover_incomplete_tasks()
        self.assertEqual(len(recoverable), 1)
        self.assertEqual(recoverable[0].task_id, "orphan-1")


@pytest.mark.security
class TestSecurityArchitecture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.audit = SecurityAuditLog(Path(self._tmp.name) / "audit.jsonl")
        self.policy = SecurityPolicyEngine(sandbox_mode=True, audit_log=self.audit)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_secret_redaction(self) -> None:
        cleaned = redact_secrets({"api_key": "sk-12345", "nested": {"password": "pw"}, "safe": "ok"})
        self.assertEqual(cleaned["api_key"], "***REDACTED***")
        self.assertEqual(cleaned["nested"]["password"], "***REDACTED***")
        self.assertEqual(cleaned["safe"], "ok")

    def test_voice_cannot_disable_sandbox(self) -> None:
        ok, msg = self.policy.can_toggle_sandbox(False, source="voice")
        self.assertFalse(ok)
        self.assertIn("blocked", msg.lower())
        ok_ui, _ = self.policy.can_toggle_sandbox(False, source="ui")
        self.assertTrue(ok_ui)

    def test_ssrf_and_scheme_protection(self) -> None:
        self.assertFalse(self.policy.check_url("http://example.com", resolve_dns=False)[0])
        self.assertFalse(self.policy.check_url("https://127.0.0.1/admin", resolve_dns=False)[0])
        self.assertFalse(self.policy.check_url("https://169.254.169.254/latest", resolve_dns=False)[0])
        self.assertTrue(self.policy.check_url("https://example.com", resolve_dns=False)[0])

    def test_sensitive_path_blocked_in_sandbox(self) -> None:
        ok, _ = self.policy.check_file_access(r"C:\Users\alice\.ssh\id_rsa")
        self.assertFalse(ok)
        ok_env, _ = self.policy.check_file_access(r"C:\project\.env")
        self.assertFalse(ok_env)

    def test_sandboxed_subprocess_runner(self) -> None:
        runner = SandboxedSubprocessRunner(audit_log=self.audit, default_timeout_s=10.0)
        res = runner.run([sys.executable, "-c", "print('hello_sandbox')"])
        self.assertTrue(res.ok, msg=str(res))
        self.assertIn("hello_sandbox", res.stdout)
        self.assertTrue((Path(self._tmp.name) / "audit.jsonl").exists())


@pytest.mark.unit
class TestTelemetryAndRegistry(unittest.TestCase):
    def test_telemetry_correlation_and_classification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tfile = Path(tmp) / "telemetry.jsonl"
            prof = StageProfiler(telemetry_file=tfile, correlation_id="abc123")
            with prof.measure("routing"):
                time.sleep(0.005)
            prof.record_metric("tokens_out", 128, unit="tokens")
            event = prof.flush(event_name="test", request_text="hello", error_category=classify_error(TimeoutError("t")))
            self.assertEqual(event["correlation_id"], "abc123")
            self.assertEqual(event["error_category"], ErrorCategory.TIMEOUT.value)
            self.assertEqual(len(event["spans"]), 1)
            parsed = json.loads(tfile.read_text(encoding="utf-8").strip())
            self.assertEqual(parsed["correlation_id"], "abc123")

    def test_registry_exports_ollama_schemas(self) -> None:
        reg = ToolRegistry()
        self.assertIn("system_info", reg.list_tools())
        self.assertTrue(reg.is_high_impact("open_command_prompt"))
        schemas = reg.get_ollama_tool_schemas(allowed_tools={"system_info"})
        self.assertEqual(len(schemas), 1)
        self.assertEqual(schemas[0]["function"]["name"], "system_info")


@pytest.mark.security
class TestComputerInteractionAgentSecurity(unittest.TestCase):
    def test_rejects_unlisted_and_unconfirmed_high_impact_tools(self) -> None:
        from core.agents import ComputerInteractionAgent
        from core.contracts import ActionResult

        with tempfile.TemporaryDirectory() as tmp:
            audit = SecurityAuditLog(Path(tmp) / "audit.jsonl")
            policy = SecurityPolicyEngine(sandbox_mode=True, audit_log=audit)
            called = {"count": 0}

            def fake_exec(tool, args):
                called["count"] += 1
                return ActionResult(True, "executed", {})

            # 1. Mode-restricted tool rejected
            agent = ComputerInteractionAgent(gui_executor=fake_exec, security_policy=policy)
            res = agent.execute("run cmd", context={"tool": "open_command_prompt", "arguments": {}})
            self.assertFalse(res.ok)
            self.assertEqual(called["count"], 0)

            # 2. High-impact tool rejected when confirm_cb defaults to fail-closed (False)
            res_hi = agent.execute(
                "press keys",
                context={"tool": "press_shortcut", "arguments": {"keys": ["ctrl", "c"]}, "allow_unlisted": True},
            )
            self.assertFalse(res_hi.ok)
            self.assertEqual(called["count"], 0)

            # 3. High-impact tool allowed when confirm_cb explicitly approves
            agent_ok = ComputerInteractionAgent(
                gui_executor=fake_exec,
                security_policy=policy,
                confirm_cb=lambda _: True,
            )
            res_ok = agent_ok.execute(
                "press keys",
                context={"tool": "press_shortcut", "arguments": {"keys": ["ctrl", "c"]}, "allow_unlisted": True},
            )
            self.assertTrue(res_ok.ok)
            self.assertEqual(called["count"], 1)


@pytest.mark.stress
class TestThreadSafetyRemediation(unittest.TestCase):
    def test_concurrent_start_menu_cache_and_tts_mute(self) -> None:
        from gui_controller import GUIController
        from voice.tts_engine import TTSEngine

        gui = GUIController()
        tts = TTSEngine()
        errors = []

        def worker():
            try:
                for _ in range(10):
                    gui._find_start_menu_matches("notepad")
                    tts.toggle_mute()
                    _ = tts._muted
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        tts.shutdown()
        self.assertEqual(errors, [])
