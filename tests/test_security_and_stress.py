"""Phase 5 Security, Reliability, and Stress Test Suite for J.A.R.V.I.S. 2.0."""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import pytest

from core.agents import AgentDispatcher
from core.models import ModelAdapter, ModelOrchestrator, ModelResponse, TokenUsage
from core.runtime import (
    AgentRole,
    AgentRuntime,
    CancellationToken,
    CheckpointStore,
    TaskRecord,
    TaskSpec,
    TaskState,
)
from core.security import SecurityAuditLog, SecurityPolicyEngine, redact_secrets
from gui_controller import GUIController
from mcp_client.bridge import MCPServerConnection, MCPServerPolicy
from memory_store import LocalMemory
from tools.registry import ToolRegistry


@pytest.mark.security
class TestPhase5SecurityMatrix(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.audit = SecurityAuditLog(Path(self._tmp.name) / "sec_audit.jsonl")
        self.policy = SecurityPolicyEngine(sandbox_mode=True, audit_log=self.audit)
        self.registry = ToolRegistry()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_malformed_and_out_of_range_tool_arguments_rejected(self) -> None:
        self.assertFalse(self.registry.validate_tool_call("unknown_tool_xyz", {})[0])
        self.assertFalse(self.registry.validate_tool_call("click_ui_element", {"x": -10, "y": 5})[0])
        self.assertFalse(self.registry.validate_tool_call("adjust_system_volume", {"delta_percent": 999})[0])
        self.assertFalse(self.registry.validate_tool_call("read_serial_snapshot", {"port": "COM3", "baud": 10})[0])
        self.assertFalse(self.registry.validate_tool_call("open_website", {})[0])

    def test_path_ssrf_and_sandbox_boundaries(self) -> None:
        for bad_path in (r"C:\Users\u\.ssh\id_rsa", r"C:\Users\u\.aws\credentials", r"C:\app\.env"):
            ok, _ = self.policy.check_file_access(bad_path)
            self.assertFalse(ok, f"Expected blocked path: {bad_path}")

        ok_win, _ = self.policy.check_file_access(r"C:\Windows\System32\drivers\etc\hosts", write=True)
        self.assertFalse(ok_win)

        for bad_url in ("http://example.com", "https://localhost:8080", "https://127.0.0.1/x", "https://169.254.169.254/"):
            ok_u, _ = self.policy.check_url(bad_url, resolve_dns=False)
            self.assertFalse(ok_u, f"Expected blocked URL: {bad_url}")

        self.assertFalse(self.policy.can_toggle_sandbox(False, source="voice")[0])

    def test_memory_expiration_and_deletion_boundaries(self) -> None:
        mem = LocalMemory(Path(self._tmp.name) / "mem.sqlite3")
        try:
            row_id = mem.record("secret", "ephemeral session token", ttl_seconds=0.05)
            time.sleep(0.08)
            self.assertEqual(mem.list_memories(kind="secret"), [])
            row2 = mem.record("note", "private note")
            self.assertTrue(mem.delete_memory(row2))
            self.assertEqual(mem.list_memories(kind="note"), [])
            self.assertFalse(mem.edit_memory(row_id, text="should fail"))
        finally:
            mem.close()

    def test_secret_redaction_nested(self) -> None:
        payload = {"api_key": "secret-1", "nested": [{"password": "p", "token": "t", "ok": 1}]}
        red = redact_secrets(payload)
        self.assertEqual(red["api_key"], "***REDACTED***")
        self.assertEqual(red["nested"][0]["password"], "***REDACTED***")
        self.assertEqual(red["nested"][0]["token"], "***REDACTED***")
        self.assertEqual(red["nested"][0]["ok"], 1)


@pytest.mark.stress
@pytest.mark.integration
class TestPhase5StressAndReliability(unittest.TestCase):
    def test_concurrent_agent_tasks_cancellation_and_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem = LocalMemory(Path(tmp) / "mem.sqlite3")
            store = CheckpointStore(Path(tmp) / "rt.sqlite3")
            rt = AgentRuntime(max_workers=4, checkpoint_store=store, memory_store=mem)
            rt.start()
            disp = AgentDispatcher(runtime=rt)

            try:
                handles = []
                for i in range(12):
                    handles.append(
                        disp.dispatch(
                            AgentRole.PLANNING,
                            f"first step {i} and then second step {i}",
                            priority=10 if i % 2 == 0 else 50,
                            correlation_id=f"stress-{i}",
                        )
                    )

                # Also submit 4 cancellable tasks
                tok = CancellationToken()
                cancel_handles = []
                for i in range(4):
                    spec = TaskSpec(name=f"cancel-{i}", timeout_s=5.0, correlation_id=f"cancel-{i}")
                    cancel_handles.append(
                        rt.submit(
                            spec,
                            lambda ctx: (ctx.token.wait(0.5), ctx.check_cancelled()),
                            parent_token=tok,
                        )
                    )
                tok.cancel()

                for h in handles:
                    rec = h.wait(timeout=10.0)
                    self.assertEqual(rec.state, TaskState.COMPLETED)
                for ch in cancel_handles:
                    rec = ch.wait(timeout=5.0)
                    self.assertEqual(rec.state, TaskState.CANCELLED)
            finally:
                rt.shutdown(wait=True)
                store.close()
                mem.close()

    def test_checkpoint_recovery_multiple_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "recover.sqlite3"
            s1 = CheckpointStore(db)
            for i in range(5):
                s1.save_task(TaskRecord(f"orphan-{i}", f"job-{i}", AgentRole.SYSTEMS, TaskState.RUNNING, i, f"c-{i}"))
                s1.save_checkpoint(f"orphan-{i}", i + 1, TaskState.RUNNING, {"step": i + 1})
            s1.close()

            s2 = CheckpointStore(db)
            rt = AgentRuntime(max_workers=2, checkpoint_store=s2)
            rec = rt.recover_incomplete_tasks()
            self.assertEqual(len(rec), 5)
            rt.shutdown(wait=True)
            s2.close()

    def test_memory_retrieval_1000_records_performance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem = LocalMemory(Path(tmp) / "scale.sqlite3")
            try:
                for i in range(1000):
                    mem.record("log", f"system event {i} gpu telemetry temperature check")
                mem.record("hardware", "ESP32 SPI pins MOSI GPIO23 MISO GPIO19 SCK GPIO18")
                # Warm cache once then measure
                mem.retrieve_semantic_context("ESP32 SPI MOSI", top_k=3)
                t0 = time.perf_counter()
                hits = mem.retrieve_semantic_context("ESP32 SPI MOSI", top_k=3)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertGreaterEqual(len(hits), 1)
                self.assertIn("GPIO23", hits[0].text)
                self.assertLess(elapsed_ms, 50.0)
            finally:
                mem.close()

    def test_model_timeout_fallback_and_mcp_crash_handling(self) -> None:
        class _FlakyAdapter(ModelAdapter):
            provider_name = "flaky"
            def health_check(self, timeout_s: float = 2.0) -> bool:
                return True
            def generate(self, model, messages, **kwargs):
                if model == "heavy":
                    raise TimeoutError("simulated timeout")
                return ModelResponse(text="fallback_ok", model=model, provider="flaky", latency_ms=2.0, usage=TokenUsage(5, 5))
            def stream(self, model, messages, **kwargs):
                if model == "heavy":
                    raise TimeoutError("simulated stream timeout")
                yield "stream_fallback_ok"

        orch = ModelOrchestrator(adapters={"ollama": _FlakyAdapter()})
        resp = orch.generate([{"role": "user", "content": "hi"}], model="heavy", fallback_models=["fast"])
        self.assertEqual(resp.text, "fallback_ok")
        streamed = list(orch.stream([{"role": "user", "content": "hi"}], model="heavy", fallback_models=["fast"]))
        self.assertEqual(streamed, ["stream_fallback_ok"])

        # MCP process crashes immediately after init
        crash_script = (
            "import json, sys\n"
            "req = json.loads(sys.stdin.readline())\n"
            "sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{}}) + '\\n')\n"
            "sys.stdout.flush()\n"
            "sys.exit(1)\n"
        )
        conn = MCPServerConnection("crash_srv", sys.executable, ["-u", "-c", crash_script], policy=MCPServerPolicy(request_timeout_s=0.3))
        try:
            conn.start()
            res = conn.call_tool("anything", {})
            self.assertFalse(res.ok)
        finally:
            conn.stop()

    def test_gui_controller_tool_exception_safety(self) -> None:
        gui = GUIController()
        gui.register_custom_action("boom_tool", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        res = gui.execute("boom_tool", {})
        self.assertFalse(res.ok)
        self.assertIn("boom", res.message)
