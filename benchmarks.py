"""Micro-benchmarking suite for J.A.R.V.I.S. production pipelines.

Measures latency and throughput across:
1. Intent Router (rule + keyword + heuristic matching)
2. Pydantic Tool Call Validation (schema parsing & guardrails)
3. Episodic Semantic Memory Retrieval (lexical + recency decay scoring)
4. Plan-Before-Act Task Decomposition (multi-step dependency resolution)
5. Grounding & Uncertainty Calibration (hallucination & discrepancy check)

Run with:
    python benchmarks.py
"""
from __future__ import annotations

import os
import sys
import time
from typing import Callable, List, Tuple

from intent_router import IntentRouter
from tools.registry import get_tool_registry
from memory_store import LocalMemory
from core.planner import TaskPlanner
from core.grounding import GroundingVerifier


def time_callable(fn: Callable[[], None], iterations: int = 100) -> Tuple[float, float]:
    """Execute fn iterations times; return (mean_ms, ops_per_sec)."""
    # Warmup
    for _ in range(min(5, iterations)):
        fn()
    start = time.perf_counter()
    for _ in range(iterations):
        fn()
    elapsed = time.perf_counter() - start
    mean_ms = (elapsed / iterations) * 1000.0
    ops_per_sec = iterations / elapsed if elapsed > 0 else float("inf")
    return mean_ms, ops_per_sec


def run_intent_router_benchmark() -> None:
    print("\n[1/5] Benchmarking Intent Router Throughput...")
    router = IntentRouter()
    queries = [
        "what time is it",
        "open notepad",
        "pause music",
        "switch to code mode",
        "what mode are you in",
        "hello jarvis",
        "system status",
        "run python test.py",
        "open chrome and search for quantum computing",
    ]

    def run_batch() -> None:
        for q in queries:
            router.route(q)

    mean_batch_ms, _ = time_callable(run_batch, iterations=200)
    per_query_ms = mean_batch_ms / len(queries)
    qps = 1000.0 / per_query_ms if per_query_ms > 0 else 0

    print(f"  Queries per batch: {len(queries)}")
    print(f"  Latency per query: {per_query_ms:.4f} ms")
    print(f"  Throughput:        {qps:,.0f} queries/sec")
    target_ms = 2.0
    status = "PASS" if per_query_ms < target_ms else "FAIL"
    print(f"  Target (< {target_ms} ms): [{status}]")


def run_tool_validation_benchmark() -> None:
    print("\n[2/5] Benchmarking Pydantic Tool Validation...")
    registry = get_tool_registry()
    sample_calls = [
        ("open_application", {"name": "notepad"}),
        ("type_in_focused_app", {"text": "print('hello world')"}),
        ("media_control", {"action": "play_pause"}),
        ("system_info", {}),
        ("run_script", {"script_path": "benchmarks.py", "dry_run": True}),
    ]

    def run_validations() -> None:
        for tool_name, args in sample_calls:
            registry.validate_tool_call(tool_name, args)

    mean_batch_ms, _ = time_callable(run_validations, iterations=500)
    per_val_ms = mean_batch_ms / len(sample_calls)
    vps = 1000.0 / per_val_ms if per_val_ms > 0 else 0

    print(f"  Tools validated:   {len(sample_calls)} per batch")
    print(f"  Latency per call:  {per_val_ms:.4f} ms")
    print(f"  Throughput:        {vps:,.0f} validations/sec")
    target_ms = 0.5
    status = "PASS" if per_val_ms < target_ms else "FAIL"
    print(f"  Target (< {target_ms} ms): [{status}]")


def run_memory_retrieval_benchmark() -> None:
    print("\n[3/5] Benchmarking Episodic Semantic Memory Retrieval...")
    test_db = "temp_bench_mem.db"
    if os.path.exists(test_db):
        try:
            os.remove(test_db)
        except OSError:
            pass

    mem = LocalMemory(test_db)
    # Seed 100 realistic records
    for i in range(100):
        mem.record("command", f"open project directory and run unit tests round {i}", ok=True)
        mem.record("outcome", f"pytest execution completed with 0 failures for round {i}", ok=True)

    query = "unit tests execution pytest"

    def run_query() -> None:
        mem.retrieve_semantic_context(query, top_k=5)

    mean_ms, ops = time_callable(run_query, iterations=100)
    print(f"  Database records:  200 records")
    print(f"  Retrieval latency: {mean_ms:.3f} ms")
    print(f"  Throughput:        {ops:,.0f} queries/sec")

    mem.close()
    if os.path.exists(test_db):
        try:
            os.remove(test_db)
        except OSError:
            pass

    target_ms = 15.0
    status = "PASS" if mean_ms < target_ms else "FAIL"
    print(f"  Target (< {target_ms} ms): [{status}]")


def run_planner_benchmark() -> None:
    print("\n[4/5] Benchmarking Plan-Before-Act Task Decomposition...")
    planner = TaskPlanner()
    complex_prompt = "first open chrome then search for neural networks and finally take a screenshot"

    def run_plan() -> None:
        planner.create_plan(complex_prompt)

    mean_ms, ops = time_callable(run_plan, iterations=300)
    print(f"  Complexity prompt: '{complex_prompt[:45]}...'")
    print(f"  Planning latency:  {mean_ms:.3f} ms")
    print(f"  Throughput:        {ops:,.0f} plans/sec")
    target_ms = 5.0
    status = "PASS" if mean_ms < target_ms else "FAIL"
    print(f"  Target (< {target_ms} ms): [{status}]")


def run_grounding_benchmark() -> None:
    print("\n[5/5] Benchmarking Grounding & Uncertainty Calibration...")
    verifier = GroundingVerifier()

    def run_verify() -> None:
        verifier.verify_action_response(
            action_name="open_app",
            action_args={"app_name": "notepad"},
            action_result={"ok": True, "message": "Opened notepad.exe"},
            ui_inspection={"title": "Untitled - Notepad"},
            proposed_response="Opened notepad.exe successfully.",
        )
        verifier.verify_factual_claim(
            claim="I finished all unit tests with 100% pass rate.",
            evidence=["Ran unit tests with 0 failures."],
        )

    mean_ms, ops = time_callable(run_verify, iterations=500)
    print(f"  Verification pair: action + factual verification")
    print(f"  Latency per check: {mean_ms:.3f} ms")
    print(f"  Throughput:        {ops:,.0f} checks/sec")
    target_ms = 2.0
    status = "PASS" if mean_ms < target_ms else "FAIL"
    print(f"  Target (< {target_ms} ms): [{status}]")


def main() -> None:
    print("=" * 65)
    print("  J.A.R.V.I.S. Production Engineering Performance Benchmarks")
    print("=" * 65)
    start_total = time.perf_counter()
    run_intent_router_benchmark()
    run_tool_validation_benchmark()
    run_memory_retrieval_benchmark()
    run_planner_benchmark()
    run_grounding_benchmark()
    elapsed = time.perf_counter() - start_total
    print("\n" + "=" * 65)
    print(f"  All benchmarks completed in {elapsed:.2f} seconds.")
    print("=" * 65)


if __name__ == "__main__":
    main()
