"""Unit tests for Repo Sentinel & Git status inspection."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from intent_router import IntentRouter
from sentinel.repo_sentinel import RepoSentinel
from tools.registry import ToolRegistry


class TestRepoSentinel(unittest.TestCase):
    def setUp(self) -> None:
        self.logs: list[str] = []
        self.sentinel = RepoSentinel(log_callback=self.logs.append)

    def test_tool_registry_and_schemas(self) -> None:
        registry = ToolRegistry()
        self.assertTrue(registry.is_known_tool("get_repo_status"))
        valid, args, err = registry.validate_tool_call("get_repo_status", {"repo_path": "."})
        self.assertTrue(valid)

    def test_intent_routing_sentinel(self) -> None:
        router = IntentRouter()
        queries = [
            "git status",
            "repo status",
            "check git",
            "uncommitted changes",
        ]
        for q in queries:
            routed = router.route(q)
            self.assertEqual(routed.name, "get_repo_status", f"Failed for {q}")
            self.assertEqual(routed.tool, "get_repo_status")

    def test_repo_status_mocked_git(self) -> None:
        def fake_run_git(args, cwd):
            if "--show-current" in args:
                return True, "main"
            elif "--porcelain=v1" in args:
                return True, " M config.py\n?? new_script.py"
            elif "-1" in args:
                return True, "a1b2c3d - Initial commit"
            return False, ""

        with patch.object(self.sentinel, "_run_git", side_effect=fake_run_git):
            res = self.sentinel.get_repo_status(".")
            self.assertTrue(res.ok)
            self.assertTrue(res.data.get("is_git"))
            self.assertEqual(res.data.get("branch"), "main")
            self.assertEqual(res.data.get("modified_count"), 1)
            self.assertEqual(res.data.get("untracked_count"), 1)
            self.assertIn("Active Branch", res.message)
            self.assertIn("main", res.message)
            self.assertIn("M config.py", res.message)

    def test_repo_status_not_a_git_repo(self) -> None:
        def fake_run_git(args, cwd):
            return False, "fatal: not a git repository (or any of the parent directories): .git"

        with patch.object(self.sentinel, "_run_git", side_effect=fake_run_git):
            res = self.sentinel.get_repo_status(".")
            self.assertTrue(res.ok)
            self.assertFalse(res.data.get("is_git"))
            self.assertIn("not a Git repository", res.message)

    def test_recent_commits_mocked(self) -> None:
        def fake_run_git(args, cwd):
            return True, "c1a2b3c - Sunando (2 hours ago): Add feature\ne4f5g6h - Sunando (1 day ago): Fix bug"

        with patch.object(self.sentinel, "_run_git", side_effect=fake_run_git):
            res = self.sentinel.get_recent_commits(2)
            self.assertTrue(res.ok)
            self.assertEqual(res.data.get("count"), 2)
            self.assertIn("Add feature", res.message)


if __name__ == "__main__":
    unittest.main()
