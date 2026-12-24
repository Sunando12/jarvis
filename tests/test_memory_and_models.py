"""Tests for Advanced Memory Architecture (Stage 3) and Model Orchestration (Stage 4)."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import pytest
from pydantic import BaseModel, Field

from core.memory import RetrievalEvalCase, evaluate_retrieval
from core.models import (
    ModelAdapter,
    ModelCapabilityRegistry,
    ModelOrchestrator,
    ModelResponse,
    TokenUsage,
)
from memory_store import LocalMemory


@pytest.mark.integration
class TestAdvancedMemory(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.mem = LocalMemory(Path(self._tmp.name) / "mem.sqlite3")

    def tearDown(self) -> None:
        self.mem.close()
        self._tmp.cleanup()

    def test_procedural_memory_and_crud(self) -> None:
        row_id = self.mem.record_procedural(
            "flash_esp32",
            ["Check COM port", "Hold BOOT", "Run esptool"],
            source="hardware_lab",
        )
        entries = self.mem.list_memories(memory_type="procedural")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].id, row_id)
        self.assertEqual(entries[0].source, "hardware_lab")

        self.assertTrue(self.mem.edit_memory(row_id, text="Updated ESP32 flash procedure"))
        updated = self.mem.list_memories(memory_type="procedural")
        self.assertIn("Updated ESP32", updated[0].text)

        self.assertTrue(self.mem.delete_memory(row_id))
        self.assertEqual(len(self.mem.list_memories(memory_type="procedural")), 0)

    def test_ttl_expiration_and_consolidation(self) -> None:
        self.mem.record("ephemeral", "temporary token state", ttl_seconds=0.05)
        self.mem.record("outcome", "pytest passed with 297 tests")
        self.mem.record("outcome", "pytest passed with 297 tests")
        time.sleep(0.08)

        stats = self.mem.consolidate(similarity_threshold=0.96)
        self.assertEqual(stats["expired_removed"], 1)
        self.assertEqual(stats["duplicates_removed"], 1)
        remaining = self.mem.list_memories()
        self.assertEqual(len(remaining), 1)

    def test_retrieval_precision_and_recall_eval(self) -> None:
        self.mem.record("coding", "Fixed asyncio deadlock in MCP bridge stdout reader")
        self.mem.record("hardware", "ESP32 I2C SDA is GPIO 21 and SCL is GPIO 22")
        self.mem.record("systems", "NVIDIA RTX 5050 GPU temperature reached 68C under load")
        self.mem.record("security", "Sandboxed subprocess runner enforces shell=False")

        cases = [
            RetrievalEvalCase("ESP32 I2C pins", {"GPIO 21"}),
            RetrievalEvalCase("MCP deadlock stdout", {"asyncio deadlock"}),
            RetrievalEvalCase("RTX 5050 thermal temperature", {"68C"}),
            RetrievalEvalCase("subprocess shell security", {"shell=False"}),
        ]

        report = evaluate_retrieval(
            lambda q, k: [r.text for r in self.mem.retrieve_semantic_context(q, top_k=k)],
            cases,
            k=2,
        )
        self.assertGreaterEqual(report.mean_recall_at_k, 0.99)
        self.assertGreaterEqual(report.mrr, 0.75)


class _StubAdapter(ModelAdapter):
    provider_name = "stub"

    def __init__(self, responses: List[str], fail_models: Optional[set[str]] = None) -> None:
        self._responses = list(responses)
        self._fail_models = fail_models or set()
        self.calls: List[str] = []

    def health_check(self, timeout_s: float = 2.0) -> bool:
        return True

    def generate(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> ModelResponse:
        self.calls.append(model)
        if model in self._fail_models:
            raise RuntimeError(f"Simulated failure on {model}")
        text = self._responses.pop(0) if self._responses else "{}"
        return ModelResponse(
            text=text,
            model=model,
            provider=self.provider_name,
            latency_ms=12.5,
            usage=TokenUsage(prompt_tokens=20, completion_tokens=10),
        )

    def stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> Iterable[str]:
        yield "ok"


class _PlanSchema(BaseModel):
    goal: str = Field(..., min_length=1)
    steps: List[str] = Field(..., min_length=1)


@pytest.mark.unit
class TestModelOrchestration(unittest.TestCase):
    def test_capability_selection(self) -> None:
        reg = ModelCapabilityRegistry()
        cap = reg.select_best(tier="heavy", require_tools=True, min_context=16000)
        self.assertIsNotNone(cap)
        self.assertGreaterEqual(cap.context_window, 16000)
        vis = reg.select_best(require_vision=True)
        self.assertIsNotNone(vis)
        self.assertEqual(vis.name, "llava:latest")

    def test_fallback_and_token_accounting(self) -> None:
        adapter = _StubAdapter(["fallback reply"], fail_models={"qwen3.8-27b-64k:latest"})
        orch = ModelOrchestrator(adapters={"ollama": adapter})
        resp = orch.generate(
            [{"role": "user", "content": "debug this"}],
            model="qwen3.8-27b-64k:latest",
            fallback_models=["qwen2.5-coder:7b"],
        )
        self.assertEqual(resp.text, "fallback reply")
        self.assertEqual(resp.model, "qwen2.5-coder:7b")
        self.assertEqual(orch.get_session_usage().total_tokens, 30)
        self.assertEqual(orch.get_average_latency_ms("qwen2.5-coder:7b"), 12.5)

    def test_structured_output_repair_retry(self) -> None:
        bad_json = '{"goal": ""}'  # fails min_length & missing steps
        good_json = json.dumps({"goal": "Build runtime", "steps": ["Define models", "Run tests"]})
        adapter = _StubAdapter([bad_json, good_json])
        orch = ModelOrchestrator(adapters={"ollama": adapter})
        parsed = orch.generate_structured([{"role": "user", "content": "plan"}], _PlanSchema)
        self.assertEqual(parsed.goal, "Build runtime")
        self.assertEqual(len(parsed.steps), 2)

    def test_streaming_and_ollama_brain_integration(self) -> None:
        from llm_brain import OllamaBrain

        adapter = _StubAdapter(["hello from orchestrator"])
        orch = ModelOrchestrator(adapters={"ollama": adapter})
        chunks = list(orch.stream([{"role": "user", "content": "hi"}], model="qwen2.5-coder:7b"))
        self.assertEqual(chunks, ["ok"])

        brain = OllamaBrain(orchestrator=orch)
        reply = brain.chat([{"role": "user", "content": "hi"}], model_override="qwen2.5-coder:7b")
        self.assertEqual(reply.text, "hello from orchestrator")
        self.assertEqual(brain.last_usage_tokens, 30)
        self.assertGreater(brain.last_latency_ms, 0.0)


@pytest.mark.integration
class TestMemoryRuntimeIntegration(unittest.TestCase):
    def test_four_memory_types_and_runtime_provenance(self) -> None:
        from core.runtime import AgentRuntime, CheckpointStore, TaskSpec

        with tempfile.TemporaryDirectory() as tmp:
            mem = LocalMemory(Path(tmp) / "mem.sqlite3")
            store = CheckpointStore(Path(tmp) / "rt.sqlite3")
            rt = AgentRuntime(max_workers=1, checkpoint_store=store, memory_store=mem)
            rt.start()
            try:
                mem.record_semantic("UART", "Asynchronous 2-wire TX/RX serial protocol", source="manual")
                sem = mem.retrieve_by_type("UART serial", memory_type="semantic", top_k=2)
                self.assertEqual(len(sem), 1)
                self.assertIn("TX/RX", sem[0].text)

                def handler(ctx):
                    self.assertIs(ctx.memory, mem)
                    return "done"

                spec = TaskSpec(name="mem_linked_job", correlation_id="corr-mem-42")
                rec = rt.submit(spec, handler).wait(timeout=5.0)
                self.assertEqual(rec.state.value, "completed")

                entries = mem.list_memories(kind="runtime_task", limit=5)
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0].metadata["correlation_id"], "corr-mem-42")
            finally:
                rt.shutdown(wait=True)
                store.close()
                mem.close()
