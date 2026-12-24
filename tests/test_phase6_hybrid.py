"""Phase 6 Tests: Hybrid AI Routing, Privacy/Cost Guards, Multi-Agent Workflows, and Voice Streaming."""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import pytest

from core.agents import AgentDispatcher
from core.models import (
    HybridRouter,
    HybridRoutingMode,
    ModelAdapter,
    ModelCapability,
    ModelCapabilityRegistry,
    ModelOrchestrator,
    ModelResponse,
    TokenUsage,
)
from core.runtime import AgentRole, AgentRuntime, CheckpointStore
from intent_router import IntentRouter
from llm_brain import OllamaBrain
from memory_store import LocalMemory


class _MockProviderAdapter(ModelAdapter):
    def __init__(self, name: str, reply: str, fail: bool = False, stream_tokens: Optional[List[str]] = None) -> None:
        self.provider_name = name
        self.reply = reply
        self.fail = fail
        self.stream_tokens = stream_tokens or [reply]
        self.calls: List[str] = []

    def health_check(self, timeout_s: float = 2.0) -> bool:
        return not self.fail

    def generate(self, model: str, messages: List[Dict[str, Any]], **kwargs: Any) -> ModelResponse:
        self.calls.append(model)
        if self.fail:
            raise RuntimeError(f"{self.provider_name} down")
        return ModelResponse(
            text=self.reply,
            model=model,
            provider=self.provider_name,
            latency_ms=8.0,
            usage=TokenUsage(prompt_tokens=500, completion_tokens=500),
        )

    def stream(self, model: str, messages: List[Dict[str, Any]], **kwargs: Any) -> Iterable[str]:
        self.calls.append(model)
        if self.fail:
            raise RuntimeError(f"{self.provider_name} stream down")
        for t in self.stream_tokens:
            yield t


def _build_hybrid_orchestrator(
    *,
    mode: HybridRoutingMode = HybridRoutingMode.LOCAL_FIRST,
    max_cost: float = 1.0,
    cloud_fail: bool = False,
    consent: bool = False,
) -> tuple[ModelOrchestrator, _MockProviderAdapter, _MockProviderAdapter]:
    reg = ModelCapabilityRegistry()
    reg.register(
        ModelCapability(
            name="gpt-4o-mini",
            provider="openai_compatible",
            context_window=128000,
            tier="heavy",
            is_local=False,
            cost_per_1k_prompt_usd=0.01,
            cost_per_1k_completion_usd=0.02,
        )
    )
    local_ad = _MockProviderAdapter("ollama", "local_reply")
    cloud_ad = _MockProviderAdapter("openai_compatible", "cloud_reply", fail=cloud_fail)
    router = HybridRouter(
        registry=reg,
        mode=mode,
        max_session_cost_usd=max_cost,
        manual_model="gpt-4o-mini",
        cloud_consent_cb=lambda _: consent,
    )
    orch = ModelOrchestrator(
        registry=reg,
        adapters={"ollama": local_ad, "openai_compatible": cloud_ad},
        hybrid_router=router,
    )
    return orch, local_ad, cloud_ad


@pytest.mark.unit
class TestHybridAIRouting(unittest.TestCase):
    def test_local_first_and_offline_only(self) -> None:
        orch, local_ad, cloud_ad = _build_hybrid_orchestrator(mode=HybridRoutingMode.LOCAL_FIRST)
        resp, dec = orch.generate_hybrid([{"role": "user", "content": "hello"}])
        self.assertEqual(resp.text, "local_reply")
        self.assertTrue(dec.is_local)
        self.assertEqual(len(cloud_ad.calls), 0)

        orch.hybrid_router.set_mode(HybridRoutingMode.OFFLINE_ONLY)
        resp_off, dec_off = orch.generate_hybrid([{"role": "user", "content": "complex"}], complexity="heavy")
        self.assertTrue(dec_off.is_local)
        self.assertEqual(len(cloud_ad.calls), 0)

    def test_cloud_first_and_fallback_to_local(self) -> None:
        orch, local_ad, cloud_ad = _build_hybrid_orchestrator(mode=HybridRoutingMode.CLOUD_FIRST, cloud_fail=False)
        resp, dec = orch.generate_hybrid([{"role": "user", "content": "summarize quantum computing"}])
        self.assertEqual(resp.text, "cloud_reply")
        self.assertFalse(dec.is_local)

        # Cloud failure falls back to local cleanly
        orch_fail, local_fb, cloud_fb = _build_hybrid_orchestrator(mode=HybridRoutingMode.CLOUD_FIRST, cloud_fail=True)
        resp_fb, _ = orch_fail.generate_hybrid([{"role": "user", "content": "summarize quantum computing"}])
        self.assertEqual(resp_fb.text, "local_reply")
        self.assertEqual(len(local_fb.calls), 1)

    def test_automatic_hybrid_privacy_and_cost_limits(self) -> None:
        orch, local_ad, cloud_ad = _build_hybrid_orchestrator(mode=HybridRoutingMode.AUTOMATIC_HYBRID, max_cost=0.01)

        # 1. Privacy-sensitive content blocks cloud
        resp_priv, dec_priv = orch.generate_hybrid(
            [{"role": "user", "content": r"Read C:\Users\alice\.ssh\id_rsa"}],
            complexity="heavy",
        )
        self.assertTrue(dec_priv.privacy_blocked_cloud)
        self.assertTrue(dec_priv.is_local)
        self.assertEqual(len(cloud_ad.calls), 0)

        # 2. Local memory flag blocks cloud without consent
        resp_mem, dec_mem = orch.generate_hybrid(
            [{"role": "user", "content": "explain architecture"}],
            complexity="heavy",
            contains_local_memory=True,
        )
        self.assertTrue(dec_mem.privacy_blocked_cloud)
        self.assertTrue(dec_mem.is_local)

        # 3. Non-sensitive heavy query routes to cloud once, exceeds $0.01 budget ($0.015), next call stays local
        resp_c1, dec_c1 = orch.generate_hybrid([{"role": "user", "content": "design distributed cache"}], complexity="heavy")
        self.assertEqual(resp_c1.text, "cloud_reply")
        self.assertFalse(dec_c1.is_local)
        self.assertGreaterEqual(orch.hybrid_router.session_cost_usd, 0.01)

        resp_c2, dec_c2 = orch.generate_hybrid([{"role": "user", "content": "design another cache"}], complexity="heavy")
        self.assertTrue(dec_c2.budget_blocked_cloud)
        self.assertTrue(dec_c2.is_local)
        self.assertEqual(resp_c2.text, "local_reply")

    def test_intent_router_hybrid_mode_commands(self) -> None:
        router = IntentRouter()
        r1 = router.route("switch to offline only")
        self.assertEqual(r1.name, "set_hybrid_mode")
        self.assertEqual(r1.arguments["mode"], "offline_only")
        self.assertEqual(router.route("hybrid status").name, "query_hybrid_mode")


@pytest.mark.integration
class TestPhase6WorkflowAndVoiceStreaming(unittest.TestCase):
    def test_voice_sentence_streaming_and_cancellation(self) -> None:
        ad = _MockProviderAdapter("ollama", "", stream_tokens=["Hello ", "sir. ", "Systems are ", "online."])
        orch = ModelOrchestrator(adapters={"ollama": ad})
        brain = OllamaBrain(orchestrator=orch)

        sentences = list(brain.stream_chat_sentences([{"role": "user", "content": "status"}], model_override="qwen2.5-coder:7b"))
        self.assertEqual(sentences, ["Hello sir.", "Systems are online."])

        abort = threading.Event()
        abort.set()
        cancelled = list(brain.stream_chat_sentences([{"role": "user", "content": "status"}], model_override="qwen2.5-coder:7b", abort_event=abort))
        self.assertEqual(cancelled, [])

    def test_multi_agent_context_preservation_and_verification_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mem = LocalMemory(Path(tmp) / "mem.sqlite3")
            mem.record_semantic("I2C", "I2C uses SDA and SCL with 4.7k pull-ups")
            store = CheckpointStore(Path(tmp) / "rt.sqlite3")
            rt = AgentRuntime(max_workers=2, checkpoint_store=store, memory_store=mem)
            rt.start()
            disp = AgentDispatcher(runtime=rt)
            try:
                plan_res = disp.run_sync(AgentRole.PLANNING, "first check I2C and then verify", correlation_id="p6-corr-1")
                self.assertTrue(plan_res.ok)

                ver_fail = disp.run_sync(
                    AgentRole.VERIFICATION,
                    "Quantum warp drive achieved 99 percent efficiency in sector 7",
                    correlation_id="p6-corr-1",
                )
                self.assertFalse(ver_fail.ok)
            finally:
                rt.shutdown(wait=True)
                store.close()
                mem.close()
