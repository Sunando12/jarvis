"""Unit tests for Local Knowledge Base & Project Notes Search."""
from __future__ import annotations

import tempfile
from pathlib import Path
import unittest

from core.knowledge_search import KnowledgeSearchEngine
from gui_controller import GUIController
from intent_router import IntentRouter


class TestKnowledgeSearchEngine(unittest.TestCase):
    """Test safe directory traversal, file filtering, and snippet extraction."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

        # Create sample files
        (self.root / "notes.md").write_text("# Project Notes\nJ.A.R.V.I.S. system architecture\nMemory subsystem details", encoding="utf-8")
        (self.root / "code.py").write_text("def run_test():\n    return 'J.A.R.V.I.S. online'\n", encoding="utf-8")

        # Create ignored directory and file
        ignored = self.root / ".git"
        ignored.mkdir()
        (ignored / "git_notes.txt").write_text("architecture secrets", encoding="utf-8")

        self.engine = KnowledgeSearchEngine(root_dir=self.root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_search_finds_keyword(self) -> None:
        results = self.engine.search("architecture")
        self.assertGreaterEqual(len(results), 1)
        self.assertIn("notes.md", results[0]["file"])
        self.assertIn("architecture", results[0]["snippet"].lower())

    def test_search_ignores_hidden_directories(self) -> None:
        results = self.engine.search("secrets")
        self.assertEqual(len(results), 0)

    def test_format_results(self) -> None:
        results = self.engine.search("subsystem")
        formatted = self.engine.format_results(results, "subsystem")
        self.assertIn("Found 1 match", formatted)
        self.assertIn("notes.md", formatted)

    def test_empty_query(self) -> None:
        results = self.engine.search("   ")
        self.assertEqual(results, [])


class TestKnowledgeSearchControllerAndRouter(unittest.TestCase):
    """Test GUIController tool execution and intent routing."""

    def test_controller_tool_execution(self) -> None:
        gui = GUIController()
        res = gui.search_knowledge_base("J.A.R.V.I.S.")
        self.assertTrue(res.ok)
        self.assertIn("results", res.data)

    def test_router_detects_search_intent(self) -> None:
        router = IntentRouter()
        res = router.route("search notes for architecture")
        self.assertEqual(res.name, "search_knowledge_base")
        self.assertEqual(res.tool, "search_knowledge_base")
        self.assertEqual(res.arguments.get("query"), "architecture")

    def test_router_detects_find_in_project(self) -> None:
        router = IntentRouter()
        res = router.route("find in project telemetry")
        self.assertEqual(res.name, "search_knowledge_base")
        self.assertEqual(res.arguments.get("query"), "telemetry")


if __name__ == "__main__":
    unittest.main()
