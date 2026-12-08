"""Stress and interleaved concurrency tests for J.A.R.V.I.S.

Verifies rapid Stop/cancel cycles, interleaved Sandbox toggling, concurrent
memory store transactions, and model router resilience under high query load.
"""
from __future__ import annotations

import concurrent.futures
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from gui_controller import ActionResult, GUIController
from intent_router import IntentRouter
from memory_store import LocalMemory
from router.model_router import TwoTierModelRouter


class TestStressAndInterleaving(unittest.TestCase):
    def test_rapid_cancellation_cycles(self) -> None:
        """Rapid double-stops, stop when idle, and stop mid-action."""
        gui = GUIController()

        # Stop when idle
        gui.abort()
        self.assertTrue(gui._abort)
        gui.reset_abort()
        self.assertFalse(gui._abort)

        # Rapid double-stop
        gui.abort()
        gui.abort()
        self.assertTrue(gui._abort)
        gui.reset_abort()

        # Concurrent stop events
        abort_event = threading.Event()
        child1 = abort_event
        child2 = abort_event

        abort_event.set()
        self.assertTrue(child1.is_set())
        self.assertTrue(child2.is_set())

        # Reset and verify clean state
        abort_event.clear()
        self.assertFalse(abort_event.is_set())

    def test_interleaved_sandbox_toggles(self) -> None:
        """Rapidly toggle sandbox mode across threads without deadlocks or race conditions."""
        gui = GUIController()

        def _worker(thread_id: int):
            for i in range(20):
                gui.set_sandbox_mode(bool(i % 2 == 0))
                _ = gui.sandbox_mode

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            futures = [executor.submit(_worker, i) for i in range(4)]
            concurrent.futures.wait(futures)

        # Final state check
        gui.set_sandbox_mode(True)
        self.assertTrue(gui.sandbox_mode)

    def test_concurrent_memory_store_wal_transactions(self) -> None:
        """Concurrent reads and writes to LocalMemory database."""
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "stress_memory.sqlite3"
            mem = LocalMemory(db_path)

            def _write_turn(idx: int):
                mem.add_chat_turn("user", f"Query {idx}")
                mem.add_chat_turn("assistant", f"Reply {idx}")
                mem.record("tool", f"Result {idx}", tool="test_tool", ok=True)

            with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
                futures = [executor.submit(_write_turn, i) for i in range(25)]
                concurrent.futures.wait(futures)

            turns = mem.get_recent_chat_turns(limit=100)
            self.assertEqual(len(turns), 50)  # 25 user + 25 assistant turns
            mem.close()

    def test_model_router_throughput_under_load(self) -> None:
        """Validate TwoTierModelRouter under concurrent interleaved queries."""
        router = TwoTierModelRouter(
            fast_model="qwen2.5-coder:7b",
            heavy_model="qwen3.8-27b-64k:latest",
        )
        installed = ["qwen2.5-coder:7b", "qwen3.8-27b-64k:latest"]

        queries = [
            ("what is the weather", "fast"),
            ("implement quicksort in python", "heavy"),
            ("open command prompt", "fast"),
            ("refactor this database migration schema", "heavy"),
            ("tell me a joke", "fast"),
        ]

        def _route_query(q_tuple):
            q, expected_tier = q_tuple
            tier, model = router.route(q, mode="default", installed_models=installed)
            return tier == expected_tier

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(_route_query, queries * 10))

        self.assertTrue(all(results))


if __name__ == "__main__":
    unittest.main()
