"""Tests for ResearchEngine (Stage 5) and 7 Specialized Agents (Stage 2)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pytest

from core.agents import AgentDispatcher
from core.research import ResearchEngine, SourceEvidence
from core.runtime import AgentRole, AgentRuntime, CheckpointStore


@pytest.mark.integration
class TestResearchEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.history = Path(self._tmp.name) / "research_history.jsonl"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_multi_source_research_conflict_detection_and_history(self) -> None:
        def provider_a(query: str, limit: int):
            return [
                SourceEvidence("web-1", "web", "Spec A", "https://a.example", "ESP32 operates at 3.3V logic and 240MHz clock")
            ]

        def provider_b(query: str, limit: int):
            return [
                SourceEvidence("web-2", "web", "Spec B", "https://b.example", "ESP32 operates at 5.0V logic and 160MHz clock")
            ]

        engine = ResearchEngine(history_file=self.history, extra_providers=[provider_a, provider_b])
        report = engine.investigate("ESP32 operating voltage clock")
        self.assertGreaterEqual(len(report.sources), 2)
        self.assertGreaterEqual(len(report.conflicts), 1)
        self.assertIn("Verified Information", report.to_markdown())

        claims = engine.verify_claims(
            ["ESP32 operates at 3.3V logic", "Mars atmosphere is 95% CO2"],
            report.sources,
        )
        self.assertIn("ESP32 operates at 3.3V logic", claims["supported"])
        self.assertIn("Mars atmosphere is 95% CO2", claims["unsupported"])

        history = engine.get_history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["query"], "ESP32 operating voltage clock")


@pytest.mark.integration
class TestSpecializedAgents(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = CheckpointStore(Path(self._tmp.name) / "rt.sqlite3")
        self.runtime = AgentRuntime(max_workers=2, checkpoint_store=self.store)
        self.runtime.start()
        self.dispatcher = AgentDispatcher(runtime=self.runtime)

    def tearDown(self) -> None:
        self.runtime.shutdown(wait=True)
        self.store.close()
        self._tmp.cleanup()

    def test_all_seven_roles_registered_and_runnable(self) -> None:
        for role in AgentRole:
            self.assertIsNotNone(self.dispatcher.get_agent(role))

        hw_res = self.dispatcher.run_sync(AgentRole.HARDWARE, "esp32 pinout")
        self.assertTrue(hw_res.ok)
        self.assertIn("ESP32", hw_res.summary)

        sys_res = self.dispatcher.run_sync(AgentRole.SYSTEMS, "check system status")
        self.assertTrue(sys_res.ok)
        self.assertGreaterEqual(len(sys_res.verified_facts), 2)

        plan_res = self.dispatcher.run_sync(AgentRole.PLANNING, "first inspect ui and then check system")
        self.assertTrue(plan_res.ok)
        self.assertEqual(plan_res.data["total_steps"], 2)

        ver_res = self.dispatcher.run_sync(
            AgentRole.VERIFICATION,
            "All unit tests passed cleanly",
            context={"evidence": ["Ran pytest: all unit tests passed cleanly."]},
        )
        self.assertTrue(ver_res.ok)

    def test_memory_playwright_citations_and_security_audit(self) -> None:
        from core.contracts import ActionResult
        from core.security import SecurityAuditLog, SecurityPolicyEngine
        from intent_router import IntentRouter
        from memory_store import LocalMemory

        self.assertEqual(IntentRouter().route("research esp32 i2c pins").name, "research")

        with tempfile.TemporaryDirectory() as tmp:
            mem = LocalMemory(Path(tmp) / "mem.sqlite3")
            mem.record("hardware", "ESP32 I2C default pins are SDA GPIO 21 and SCL GPIO 22")
            store = CheckpointStore(Path(tmp) / "rt2.sqlite3")
            rt = AgentRuntime(max_workers=2, checkpoint_store=store, memory_store=mem)
            rt.start()
            audit = SecurityAuditLog(Path(tmp) / "audit.jsonl")
            policy = SecurityPolicyEngine(sandbox_mode=True, audit_log=audit)

            class _StubPlaywright:
                def web_search(self, query: str, max_results: int = 5):
                    return ActionResult(
                        True,
                        "ok",
                        data={"results": [{"title": "ESP32 Docs", "url": "https://docs.espressif.com", "snippet": "GPIO 21 SDA, GPIO 22 SCL"}]},
                    )

            engine = ResearchEngine(history_file=Path(tmp) / "hist.jsonl")
            engine.attach_memory_provider(mem)
            engine.attach_playwright_provider(_StubPlaywright())

            disp = AgentDispatcher(runtime=rt, security_policy=policy, research_engine=engine)
            try:
                res = disp.run_sync(AgentRole.RESEARCH, "ESP32 I2C GPIO 21", correlation_id="corr-p3-01")
                self.assertTrue(res.ok)
                self.assertGreaterEqual(len(res.data["citations"]), 2)

                plan_res = disp.run_sync(AgentRole.PLANNING, "first inspect ui and then check system", correlation_id="corr-p3-01")
                self.assertTrue(plan_res.ok)
                procs = mem.list_memories(memory_type="procedural")
                self.assertEqual(len(procs), 1)

                ver_res = disp.run_sync(AgentRole.VERIFICATION, "ESP32 I2C uses GPIO 21", correlation_id="corr-p3-01")
                self.assertTrue(ver_res.ok)

                audit_lines = (Path(tmp) / "audit.jsonl").read_text(encoding="utf-8").splitlines()
                self.assertGreaterEqual(len(audit_lines), 1)
                self.assertIn("corr-p3-01", audit_lines[0])
            finally:
                rt.shutdown(wait=True)
                store.close()
                mem.close()
