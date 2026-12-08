"""Local Knowledge Base & Project Code/Notes Search Engine for J.A.R.V.I.S.

Provides fast, safe, read-only keyword searches across markdown notes, documentation,
and project source files with file/line snippet extraction.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set


class KnowledgeSearchEngine:
    """Traverses workspace documents and notes safely without shell commands or network calls."""

    DEFAULT_EXTENSIONS: Set[str] = {
        ".md", ".txt", ".py", ".json", ".yaml", ".yml", ".ini", ".cfg", ".toml", ".rst"
    }

    IGNORED_DIRS: Set[str] = {
        ".git", "__pycache__", ".backups", "venv", ".venv", "env",
        "node_modules", ".pytest_cache", ".idea", ".vscode", "build", "dist"
    }

    MAX_FILE_SIZE_BYTES: int = 500 * 1024  # 500 KB limit per file to avoid huge assets

    def __init__(self, root_dir: Optional[str | Path] = None) -> None:
        self.root_dir = Path(root_dir).resolve() if root_dir else Path.cwd()

    def search(
        self,
        query: str,
        target_dir: Optional[str | Path] = None,
        max_results: int = 5,
        extensions: Optional[Set[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Search text files for the query string, returning ranked matches with snippets."""
        q = query.strip().lower()
        if not q:
            return []

        search_root = Path(target_dir).resolve() if target_dir else self.root_dir
        if not search_root.exists():
            return []

        valid_exts = extensions or self.DEFAULT_EXTENSIONS
        matches: List[Dict[str, Any]] = []

        try:
            for current_root, dirs, files in os.walk(search_root):
                # Filter out ignored directories in-place to prevent traversing them
                dirs[:] = [d for d in dirs if d not in self.IGNORED_DIRS and not d.startswith(".")]

                for fname in files:
                    ext = os.path.splitext(fname)[1].lower()
                    if ext not in valid_exts:
                        continue

                    full_path = Path(current_root) / fname
                    try:
                        st = full_path.stat()
                        if st.st_size > self.MAX_FILE_SIZE_BYTES or st.st_size == 0:
                            continue
                    except OSError:
                        continue

                    rel_path = str(full_path.relative_to(self.root_dir)) if self.root_dir in full_path.parents or full_path == self.root_dir else str(full_path)

                    file_matches = self._search_file(full_path, rel_path, q)
                    matches.extend(file_matches)
                    if len(matches) >= max_results * 4:  # Pre-filter cap
                        break

                if len(matches) >= max_results * 4:
                    break
        except Exception:
            pass

        # Sort matches by line relevance / query presence and trim
        matches.sort(key=lambda m: m["score"], reverse=True)
        return matches[:max_results]

    def _search_file(self, full_path: Path, rel_path: str, q: str) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                for line_no, raw_line in enumerate(f, start=1):
                    lower_line = raw_line.lower()
                    if q in lower_line:
                        snippet = raw_line.strip()
                        # Shorten overly long lines for clean UI display
                        if len(snippet) > 120:
                            snippet = snippet[:117] + "..."
                        score = lower_line.count(q) * 10
                        if snippet.lower().startswith(q) or f" {q} " in lower_line:
                            score += 5
                        results.append({
                            "file": rel_path,
                            "line": line_no,
                            "snippet": snippet,
                            "score": score,
                        })
                        if len(results) >= 5:
                            break
        except Exception:
            pass
        return results

    def format_results(self, results: List[Dict[str, Any]], query: str) -> str:
        """Format matching results into a clear, readable summary."""
        if not results:
            return f"No matches found for '{query}' in project knowledge base."

        lines = [f"Found {len(results)} match{'es' if len(results) > 1 else ''} for '{query}':"]
        for idx, m in enumerate(results, 1):
            lines.append(f"{idx}. {m['file']}:{m['line']} → {m['snippet']}")
        return "\n".join(lines)
