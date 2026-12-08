"""Unit tests for production-grade intelligence, grounding, telemetry, and diagnostics."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest

from core.planner import TaskPlanner, TaskPlan, PlanStep
from core.grounding import GroundingVerifier, GroundingReport
from core.telemetry import StageProfiler
from core.doctor import DoctorDiagnostic
from memory_store import LocalMemory


class TestTaskPlanner(unittest.TestCase):
    def setUp(self) -> None:
        self.planner = TaskPlanner()

    def test_single_step_classification(self) -> None:
        self.assertFalse(self.planner.is_complex_request("what time is it"))
        self.assertFalse(self.planner.is_complex_request("open notepad"))
        self.assertFalse(self.planner.is_complex_request("mute audio"))

    def test_multi_step_classification(self) -> None:
        self.assertTrue(self.planner.is_complex_request("open chrome and then play music"))
        self.assertTrue(self.planner.is_complex_request("first check git status, then commit, then push"))
        self.assertTrue(self.planner.is_complex_request("search google for docs and also take a screenshot"))

    def test_plan_generation_single_step(self) -> None:
        plan = self.planner.create_plan("open notepad")
        self.assertFalse(plan.is_multi_step)
        self.assertEqual(len(plan.steps), 1)

    def test_plan_generation_multi_step(self) -> None:
        prompt = "open spotify and play jazz music"
        plan = self.planner.create_plan(prompt)
        self.assertTrue(plan.is_multi_step)
        self.assertGreaterEqual(len(plan.steps), 2)
        formatted = self.planner.format_progress(plan)
        self.assertIn("[PENDING]", formatted)

    def test_prerequisites_check(self) -> None:
        step = PlanStep(
            step_id=1,
            description="Open notepad",
            tool_hint="open_app",
            prerequisites=["notepad.exe"],
        )
        # notepad is standard on Windows
        self.assertTrue(self.planner.check_prerequisites(step))

        missing_step = PlanStep(
            step_id=2,
            description="Open non-existent application",
            tool_hint="open_app",
            prerequisites=["non_existent_fake_app_xyz_123.exe"],
        )
        self.assertFalse(self.planner.check_prerequisites(missing_step))


class TestGroundingVerifier(unittest.TestCase):
    def setUp(self) -> None:
        self.verifier = GroundingVerifier()

    def test_verified_action_response(self) -> None:
        report = self.verifier.verify_action_response(
            action_name="open_app",
            action_args={"app_name": "notepad"},
            action_result={"ok": True, "message": "Opened notepad.exe"},
            ui_inspection={"title": "Untitled - Notepad"},
            proposed_response="Opened notepad successfully.",
        )
        self.assertTrue(report.verified)
        self.assertGreaterEqual(report.confidence, 0.8)

    def test_action_failure_correction(self) -> None:
        # Action failed, but proposed response claimed success
        report = self.verifier.verify_action_response(
            action_name="open_app",
            action_args={"app_name": "photoshop"},
            action_result={"ok": False, "message": "photoshop.exe not found on system PATH"},
            ui_inspection={},
            proposed_response="Opened photoshop successfully.",
        )
        self.assertFalse(report.verified)
        self.assertIn("failed", report.calibrated_response.lower())

    def test_window_title_discrepancy(self) -> None:
        # Action claimed ok, but active window is completely different
        report = self.verifier.verify_action_response(
            action_name="open_app",
            action_args={"app_name": "calc"},
            action_result={"ok": True, "message": "Launched calc"},
            ui_inspection={"title": "Task Manager"},
            proposed_response="Calculator is open.",
        )
        self.assertFalse(report.verified)
        self.assertIn("Task Manager", report.calibrated_response)

    def test_factual_claim_calibration(self) -> None:
        evidence = ["Ran 5 unit tests with 0 failures."]
        grounded = self.verifier.verify_factual_claim(
            claim="All unit tests passed with 0 failures.",
            evidence=evidence,
        )
        self.assertTrue(grounded.verified)

        ungrounded = self.verifier.verify_factual_claim(
            claim="We also deployed the microservice to AWS cloud and sent an email.",
            evidence=evidence,
        )
        self.assertFalse(ungrounded.verified)
        self.assertIn("uncertain", ungrounded.calibrated_response.lower())


class TestStageProfiler(unittest.TestCase):
    def test_stage_profiling_and_summary(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False) as tf:
            temp_path = tf.name

        try:
            profiler = StageProfiler(log_file=temp_path)
            with profiler.measure("routing"):
                time.sleep(0.01)
            with profiler.measure("tool_exec"):
                time.sleep(0.01)

            summary = profiler.format_perf_summary()
            self.assertIn("routing=", summary)
            self.assertIn("tool_exec=", summary)

            profiler.flush(event_name="test_event", request_text="sample query")

            with open(temp_path, "r", encoding="utf-8") as f:
                lines = [line.strip() for line in f if line.strip()]
            self.assertEqual(len(lines), 1)
            record = json.loads(lines[0])
            self.assertEqual(record["event"], "test_event")
            self.assertIn("routing_ms", record["stages"])
            self.assertIn("tool_exec_ms", record["stages"])
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)


class TestDoctorDiagnostic(unittest.TestCase):
    def test_doctor_diagnostic_runs_cleanly(self) -> None:
        doctor = DoctorDiagnostic()
        report = doctor.generate_report()
        self.assertIn("summary", report)
        self.assertIn("checks", report)
        self.assertIn("passed", report["summary"])
        check_names = [c["name"] for c in report["checks"]]
        self.assertIn("pydantic", check_names)
        self.assertIn("sqlite3", check_names)
        self.assertIn("logs_dir", check_names)


class TestEpisodicSemanticMemory(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.temp_db_fd)
        self.memory = LocalMemory(self.temp_db_path)

    def tearDown(self) -> None:
        if os.path.exists(self.temp_db_path):
            try:
                os.remove(self.temp_db_path)
            except OSError:
                pass

    def test_semantic_retrieval_ranking(self) -> None:
        self.memory.record("command", "open chrome and visit python documentation", ok=True)
        self.memory.record("command", "play rock and roll music on spotify", ok=True)
        self.memory.record("command", "search git commits for pull request 42", ok=True)

        results = self.memory.retrieve_semantic_context("python documentation", top_k=2)
        self.assertGreaterEqual(len(results), 1)
        self.assertIn("python", results[0].text.lower())

    def test_build_episodic_context(self) -> None:
        self.memory.record("outcome", "Successfully restarted local Ollama service", ok=True)
        ctx = self.memory.build_episodic_context("ollama service status", top_k=2)
        self.assertIn("Relevant Past Context", ctx)
        self.assertIn("restarted", ctx.lower())


if __name__ == "__main__":
    unittest.main()
