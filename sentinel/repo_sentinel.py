"""Repo Sentinel & Workspace Version Control Monitor for J.A.R.V.I.S.

Provides non-destructive Git workspace status, branch tracking, uncommitted change audits,
and recent commit summaries without modifying repository state or files.
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from gui_controller import ActionResult

logger = logging.getLogger("jarvis.sentinel")


class RepoSentinel:
    """Safe read-only Git repository and workspace inspector."""

    def __init__(self, log_callback: Any = None) -> None:
        self.log = log_callback or (lambda _: None)

    def _run_git(self, args: List[str], cwd: Path) -> Tuple[bool, str]:
        try:
            res = subprocess.run(
                ["git"] + args,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if res.returncode == 0:
                return True, res.stdout.strip()
            return False, res.stderr.strip()
        except FileNotFoundError:
            return False, "Git executable not found in system PATH."
        except Exception as exc:
            return False, str(exc)

    def get_repo_status(self, repo_dir: str = ".") -> ActionResult:
        """Inspect branch, uncommitted modifications, and last commit."""
        target = Path(repo_dir).resolve()
        if not target.exists():
            return ActionResult(False, f"Target directory '{repo_dir}' does not exist.", data={})

        ok_branch, branch = self._run_git(["branch", "--show-current"], target)
        if not ok_branch:
            # Check if this is even a git repository
            if "not a git repository" in branch.lower():
                return ActionResult(True, f"Directory '{target.name}' is not a Git repository.", data={"is_git": False})
            return ActionResult(False, f"Git status check failed: {branch}", data={"error": branch})

        ok_status, status_out = self._run_git(["status", "--porcelain=v1"], target)
        ok_log, last_commit = self._run_git(["log", "-1", "--oneline"], target)

        modified = []
        untracked = []
        if ok_status and status_out:
            for line in status_out.splitlines():
                if line.startswith("??"):
                    untracked.append(line[3:].strip())
                else:
                    modified.append(line.strip())

        lines = [
            f"=== Repository Status: {target.name} ===",
            f"Active Branch    : {branch if branch else '(detached HEAD)'}",
            f"Latest Commit    : {last_commit if ok_log else 'No commits yet'}",
            f"Modified Files   : {len(modified)}",
            f"Untracked Files  : {len(untracked)}",
        ]

        if modified:
            lines.append("\nModified entries:")
            for m in modified[:8]:
                lines.append(f"  {m}")
            if len(modified) > 8:
                lines.append(f"  ... and {len(modified) - 8} more.")

        if untracked:
            lines.append("\nUntracked entries:")
            for u in untracked[:5]:
                lines.append(f"  ?? {u}")
            if len(untracked) > 5:
                lines.append(f"  ... and {len(untracked) - 5} more.")

        summary = "\n".join(lines)
        self.log(f"Repo sentinel inspected {target.name}: {len(modified)} modified, {len(untracked)} untracked.")
        return ActionResult(
            True,
            summary,
            data={
                "is_git": True,
                "branch": branch,
                "modified_count": len(modified),
                "untracked_count": len(untracked),
                "latest_commit": last_commit,
            },
        )

    def get_recent_commits(self, count: int = 5, repo_dir: str = ".") -> ActionResult:
        """Fetch log of recent commits."""
        target = Path(repo_dir).resolve()
        ok, out = self._run_git(["log", f"-n{max(1, count)}", "--pretty=format:%h - %an (%ar): %s"], target)
        if not ok:
            return ActionResult(False, f"Failed to retrieve commit history: {out}", data={})

        if not out:
            return ActionResult(True, "No commits found in repository.", data={"commits": []})

        commits = out.splitlines()
        report = f"Recent {len(commits)} commit(s) on {target.name}:\n" + "\n".join(f"• {c}" for c in commits)
        return ActionResult(True, report, data={"commits": commits, "count": len(commits)})


_GLOBAL_REPO_SENTINEL: Optional[RepoSentinel] = None


def get_repo_sentinel() -> RepoSentinel:
    """Return singleton RepoSentinel instance."""
    global _GLOBAL_REPO_SENTINEL
    if _GLOBAL_REPO_SENTINEL is None:
        _GLOBAL_REPO_SENTINEL = RepoSentinel()
    return _GLOBAL_REPO_SENTINEL
