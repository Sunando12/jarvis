"""Private, local-only adaptive memory for J.A.R.V.I.S.

This is feedback and retrieval memory—not live model training.  All data stays
in a SQLite file under this project unless the user explicitly exports it.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, List, Optional, Set


@dataclass(frozen=True)
class MemoryRecord:
    kind: str
    text: str
    metadata: dict[str, Any]


class LocalMemory:
    def __init__(self, database: Path | str) -> None:
        self._lock = threading.Lock()
        db_path = Path(database)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(db_path, check_same_thread=False, timeout=15.0)
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, kind TEXT NOT NULL, text TEXT NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}', created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY, role TEXT NOT NULL, content TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        self._connection.commit()

    def set_preference(self, key: str, value: str) -> None:
        with self._lock:
            self._connection.execute(
                "INSERT INTO preferences(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP",
                (key, value),
            )
            self._connection.commit()

    def get_preference(self, key: str) -> str | None:
        with self._lock:
            row = self._connection.execute("SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
            return str(row[0]) if row else None

    # ── Layer 1: Durable User Facts ─────────────────────────────────────
    def set_user_fact(self, key: str, value: str) -> None:
        """Store persistent user fact or preference across sessions."""
        self.set_preference(key, value)

    def get_user_fact(self, key: str) -> str | None:
        return self.get_preference(key)

    def get_all_user_facts(self) -> dict[str, str]:
        rows = self._connection.execute("SELECT key, value FROM preferences ORDER BY key").fetchall()
        return {str(row[0]): str(row[1]) for row in rows}

    def set_session_tone(self, tone: str) -> None:
        """Store the most recently detected user conversational tone."""
        self.set_preference("session_tone", tone)

    def get_session_tone(self) -> str | None:
        return self.get_preference("session_tone")

    # ── Layer 2: Rolling Conversational Turns ───────────────────────────
    def add_chat_turn(self, role: str, content: str) -> None:
        """Record dialogue turn (user or assistant) for back-and-forth coherence."""
        with self._lock:
            self._connection.execute(
                "INSERT INTO chat_history(role, content) VALUES (?, ?)",
                (role, content[:4000]),
            )
            self._connection.commit()

    def get_recent_chat_turns(self, limit: int = 8) -> list[dict[str, str]]:
        """Return chronological recent turns up to limit."""
        with self._lock:
            rows = self._connection.execute(
                "SELECT role, content FROM chat_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [{"role": str(row[0]), "content": str(row[1])} for row in reversed(rows)]

    def build_persona_context(self, chat_turn_limit: int = 6) -> str:
        """Format durable facts and recent turns for LLM prompt context."""
        facts = self.get_all_user_facts()
        tone = facts.pop("session_tone", None)
        facts_str = ", ".join(f"{k}: {v}" for k, v in facts.items()) if facts else "None recorded yet."
        turns = self.get_recent_chat_turns(limit=chat_turn_limit)
        turns_str = "\n".join(f"{t['role'].capitalize()}: {t['content']}" for t in turns) if turns else "No prior dialogue."
        tone_str = f"Current Tone Context: {tone}\n" if tone else ""
        return f"{tone_str}Durable Facts: {facts_str}\nRecent Dialogue:\n{turns_str}"

    def record(self, kind: str, text: str, **metadata: Any) -> None:
        with self._lock:
            self._connection.execute(
                "INSERT INTO events(kind, text, metadata) VALUES (?, ?, ?)",
                (kind, text[:2000], json.dumps(metadata, ensure_ascii=False)),
            )
            self._connection.commit()

    def context(self, limit: int = 8) -> list[MemoryRecord]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT kind, text, metadata FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [MemoryRecord(kind, text, json.loads(metadata)) for kind, text, metadata in reversed(rows)]

    def retrieve_semantic_context(
        self,
        query: str,
        top_k: int = 3,
        kind_filter: Optional[Set[str]] = None,
        candidate_limit: int = 80,
    ) -> List[MemoryRecord]:
        """Retrieve top-K past events scored by keyword overlap + recency decay."""
        query_tokens = set(re.findall(r"\b[a-zA-Z0-9_-]{3,}\b", query.lower()))
        if not query_tokens:
            return self.context(limit=top_k)

        rows = self._connection.execute(
            "SELECT kind, text, metadata FROM events ORDER BY id DESC LIMIT ?",
            (candidate_limit,),
        ).fetchall()

        scored: List[tuple[float, MemoryRecord]] = []
        for age_rank, (kind, text, metadata_str) in enumerate(rows):
            if kind_filter and kind not in kind_filter:
                continue
            meta = json.loads(metadata_str)
            doc_text = (text + " " + " ".join(str(v) for v in meta.values())).lower()
            doc_tokens = set(re.findall(r"\b[a-zA-Z0-9_-]{3,}\b", doc_text))

            overlap = len(query_tokens.intersection(doc_tokens))
            if overlap == 0:
                continue

            # Hybrid score: token overlap + recency decay
            recency_weight = 1.0 / (1.0 + 0.05 * age_rank)
            score = (overlap * 2.5) + recency_weight
            scored.append((score, MemoryRecord(kind, text, meta)))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [record for _, record in scored[:top_k]]

    def build_episodic_context(self, query: str, top_k: int = 3) -> str:
        """Construct a compact episodic summary string relevant to query."""
        records = self.retrieve_semantic_context(query, top_k=top_k)
        if not records:
            return ""
        lines = ["Relevant Past Context:"]
        for r in records:
            lines.append(f"- [{r.kind}] {r.text[:120]}")
        return "\n".join(lines)

    def export_fine_tuning_rows(self) -> Iterable[dict[str, Any]]:
        """Return explicitly exportable feedback rows; does not write or upload anything."""
        for record in self.context(limit=10_000):
            if record.kind in {"command", "outcome", "correction"}:
                yield {"kind": record.kind, "text": record.text, "metadata": record.metadata}

    def close(self) -> None:
        self._connection.close()
