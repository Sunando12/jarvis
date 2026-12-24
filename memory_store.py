"""Private, local-only adaptive memory for J.A.R.V.I.S.

Supports hybrid retrieval (SQLite FTS5 + local vector embeddings + recency decay),
episodic, procedural, and preference memory layers, provenance tracking, TTL expiration,
consolidation, and user inspection/editing/deletion. All data stays local in SQLite.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

from core.memory.embeddings import (
    cosine_similarity,
    embed_text_local,
    pack_embedding,
    unpack_embedding,
)


@dataclass(frozen=True)
class MemoryRecord:
    kind: str
    text: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class MemoryEntry:
    id: int
    kind: str
    memory_type: str
    text: str
    metadata: dict[str, Any]
    source: str
    confidence: float
    expires_at: Optional[float]
    created_at: str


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
                id INTEGER PRIMARY KEY,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}',
                memory_type TEXT NOT NULL DEFAULT 'episodic',
                source TEXT NOT NULL DEFAULT 'runtime',
                confidence REAL NOT NULL DEFAULT 1.0,
                embedding BLOB,
                expires_at REAL,
                access_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY, role TEXT NOT NULL, content TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        self._migrate_events_schema()
        self._fts_enabled = self._init_fts5()
        self._doc_cache: Dict[int, tuple[Set[str], dict[str, Any], List[float]]] = {}
        self._pending_access_counts: Dict[int, int] = {}
        self._connection.commit()

    def _migrate_events_schema(self) -> None:
        """Add new columns safely when opening an older J.A.R.V.I.S. SQLite database."""
        existing = {
            row[1]
            for row in self._connection.execute("PRAGMA table_info(events)").fetchall()
        }
        migrations = {
            "memory_type": "ALTER TABLE events ADD COLUMN memory_type TEXT NOT NULL DEFAULT 'episodic'",
            "source": "ALTER TABLE events ADD COLUMN source TEXT NOT NULL DEFAULT 'runtime'",
            "confidence": "ALTER TABLE events ADD COLUMN confidence REAL NOT NULL DEFAULT 1.0",
            "embedding": "ALTER TABLE events ADD COLUMN embedding BLOB",
            "expires_at": "ALTER TABLE events ADD COLUMN expires_at REAL",
            "access_count": "ALTER TABLE events ADD COLUMN access_count INTEGER NOT NULL DEFAULT 0",
        }
        for col, ddl in migrations.items():
            if col not in existing:
                self._connection.execute(ddl)

    def _init_fts5(self) -> bool:
        """Initialize FTS5 virtual table and sync triggers if supported by SQLite build."""
        try:
            self._connection.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
                    text, kind, content='events', content_rowid='id'
                );
                CREATE TRIGGER IF NOT EXISTS events_ai AFTER INSERT ON events BEGIN
                    INSERT INTO events_fts(rowid, text, kind) VALUES (new.id, new.text, new.kind);
                END;
                CREATE TRIGGER IF NOT EXISTS events_ad AFTER DELETE ON events BEGIN
                    INSERT INTO events_fts(events_fts, rowid, text, kind) VALUES('delete', old.id, old.text, old.kind);
                END;
                CREATE TRIGGER IF NOT EXISTS events_au AFTER UPDATE ON events BEGIN
                    INSERT INTO events_fts(events_fts, rowid, text, kind) VALUES('delete', old.id, old.text, old.kind);
                    INSERT INTO events_fts(rowid, text, kind) VALUES (new.id, new.text, new.kind);
                END;
                """
            )
            return True
        except sqlite3.OperationalError:
            return False

    # ── Layer 1: Durable User Preferences & Facts ───────────────────────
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

    def delete_preference(self, key: str) -> bool:
        with self._lock:
            cur = self._connection.execute("DELETE FROM preferences WHERE key=?", (key,))
            self._connection.commit()
            return cur.rowcount > 0

    def set_user_fact(self, key: str, value: str) -> None:
        """Store persistent user fact or preference across sessions."""
        self.set_preference(key, value)

    def get_user_fact(self, key: str) -> str | None:
        return self.get_preference(key)

    def get_all_user_facts(self) -> dict[str, str]:
        with self._lock:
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

    # ── Layer 3: Episodic & Procedural Memory with Provenance & Vectors ─
    def record(
        self,
        kind: str,
        text: str,
        *,
        memory_type: str = "episodic",
        source: str = "runtime",
        confidence: float = 1.0,
        ttl_seconds: Optional[float] = None,
        **metadata: Any,
    ) -> int:
        """Store an episodic or procedural memory record with local embedding and provenance."""
        clean_text = text[:2000]
        meta_json = json.dumps(metadata, ensure_ascii=False)
        embed_source = f"{kind} {clean_text} " + " ".join(str(v) for v in metadata.values())
        emb_blob = pack_embedding(embed_text_local(embed_source))
        expires_at = (time.time() + ttl_seconds) if ttl_seconds is not None else None

        with self._lock:
            cur = self._connection.execute(
                "INSERT INTO events(kind, text, metadata, memory_type, source, confidence, embedding, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (kind, clean_text, meta_json, memory_type, source, float(confidence), emb_blob, expires_at),
            )
            self._connection.commit()
            return int(cur.lastrowid)

    def record_procedural(
        self,
        procedure_name: str,
        steps: List[str],
        *,
        source: str = "agent",
        confidence: float = 1.0,
        **metadata: Any,
    ) -> int:
        """Store a reusable procedural workflow memory."""
        text = f"Procedure '{procedure_name}': " + " -> ".join(steps)
        return self.record(
            "procedure",
            text,
            memory_type="procedural",
            source=source,
            confidence=confidence,
            procedure_name=procedure_name,
            steps=steps,
            **metadata,
        )

    def record_semantic(
        self,
        concept: str,
        fact: str,
        *,
        source: str = "knowledge",
        confidence: float = 1.0,
        ttl_seconds: Optional[float] = None,
        **metadata: Any,
    ) -> int:
        """Store a durable semantic knowledge fact."""
        text = f"{concept}: {fact}"
        return self.record(
            "semantic_fact",
            text,
            memory_type="semantic",
            source=source,
            confidence=confidence,
            ttl_seconds=ttl_seconds,
            concept=concept,
            **metadata,
        )

    def retrieve_by_type(
        self,
        query: str,
        memory_type: str,
        top_k: int = 3,
    ) -> List[MemoryRecord]:
        """Retrieve hybrid-ranked memories filtered to a specific memory type."""
        return self.retrieve_semantic_context(
            query,
            top_k=top_k,
            memory_type_filter={memory_type},
        )

    def context(self, limit: int = 8) -> list[MemoryRecord]:
        now = time.time()
        with self._lock:
            rows = self._connection.execute(
                "SELECT kind, text, metadata FROM events "
                "WHERE expires_at IS NULL OR expires_at > ? "
                "ORDER BY id DESC LIMIT ?",
                (now, limit),
            ).fetchall()
        return [MemoryRecord(kind, text, json.loads(metadata)) for kind, text, metadata in reversed(rows)]

    def retrieve_semantic_context(
        self,
        query: str,
        top_k: int = 3,
        kind_filter: Optional[Set[str]] = None,
        memory_type_filter: Optional[Set[str]] = None,
        candidate_limit: int = 120,
    ) -> List[MemoryRecord]:
        """Hybrid retrieval combining FTS5 lexical match, dense cosine similarity, recency, and confidence."""
        query_tokens = set(re.findall(r"\b[a-zA-Z0-9_-]{3,}\b", query.lower()))
        if not query_tokens:
            return self.context(limit=top_k)

        query_vec_raw = embed_text_local(query)
        try:
            import numpy as _np
            query_vec: Any = _np.asarray(query_vec_raw, dtype=_np.float32)
        except ImportError:
            _np = None  # type: ignore[assignment]
            query_vec = query_vec_raw
        now = time.time()

        with self._lock:
            fts_ids: Set[int] = set()
            if self._fts_enabled:
                try:
                    fts_terms = " OR ".join(f'"{t}"' for t in list(query_tokens)[:8])
                    if fts_terms:
                        fts_rows = self._connection.execute(
                            "SELECT rowid FROM events_fts WHERE events_fts MATCH ? LIMIT ?",
                            (fts_terms, candidate_limit),
                        ).fetchall()
                        fts_ids = {int(r[0]) for r in fts_rows}
                except sqlite3.OperationalError:
                    fts_ids = set()

            rows = self._connection.execute(
                "SELECT id, kind, text, metadata, memory_type, confidence "
                "FROM events WHERE expires_at IS NULL OR expires_at > ? "
                "ORDER BY id DESC LIMIT ?",
                (now, candidate_limit),
            ).fetchall()

        scored: List[tuple[float, int, MemoryRecord]] = []
        for age_rank, (row_id, kind, text, metadata_str, mem_type, confidence) in enumerate(rows):
            if kind_filter and kind not in kind_filter:
                continue
            if memory_type_filter and mem_type not in memory_type_filter:
                continue

            rid = int(row_id)
            cached = self._doc_cache.get(rid)
            if cached is not None:
                doc_tokens, meta, doc_vec = cached
            else:
                meta = json.loads(metadata_str)
                doc_text = (text + " " + " ".join(str(v) for v in meta.values())).lower()
                doc_tokens = set(re.findall(r"\b[a-zA-Z0-9_-]{3,}\b", doc_text))
                with self._lock:
                    emb_row = self._connection.execute("SELECT embedding FROM events WHERE id=?", (rid,)).fetchone()
                emb_blob = emb_row[0] if emb_row else None
                doc_vec_raw = unpack_embedding(emb_blob) if emb_blob else embed_text_local(doc_text)
                doc_vec: Any = _np.asarray(doc_vec_raw, dtype=_np.float32) if _np is not None else doc_vec_raw
                if len(self._doc_cache) < 2000:
                    self._doc_cache[rid] = (doc_tokens, meta, doc_vec)

            overlap = len(query_tokens.intersection(doc_tokens))
            vec_sim = cosine_similarity(query_vec, doc_vec)

            if overlap == 0 and rid not in fts_ids and vec_sim < 0.18:
                continue

            fts_bonus = 1.2 if rid in fts_ids else 0.0
            recency_weight = 1.0 / (1.0 + 0.04 * age_rank)
            conf_weight = max(0.2, min(1.5, float(confidence or 1.0)))
            score = ((overlap * 2.0) + (vec_sim * 4.5) + fts_bonus + recency_weight) * conf_weight
            scored.append((score, rid, MemoryRecord(kind, text, meta)))

        scored.sort(key=lambda x: x[0], reverse=True)
        top_items = scored[:top_k]

        if top_items:
            with self._lock:
                for _, rid, _ in top_items:
                    self._pending_access_counts[rid] = self._pending_access_counts.get(rid, 0) + 1
                if sum(self._pending_access_counts.values()) >= 25:
                    self._flush_access_counts_locked()

        return [item[2] for item in top_items]

    def _flush_access_counts_locked(self) -> None:
        if not self._pending_access_counts:
            return
        for rid, delta in self._pending_access_counts.items():
            self._connection.execute(
                "UPDATE events SET access_count = access_count + ? WHERE id = ?",
                (delta, rid),
            )
        self._pending_access_counts.clear()
        self._connection.commit()

    def build_episodic_context(self, query: str, top_k: int = 3) -> str:
        """Construct a compact episodic summary string relevant to query."""
        records = self.retrieve_semantic_context(query, top_k=top_k)
        if not records:
            return ""
        lines = ["Relevant Past Context:"]
        for r in records:
            lines.append(f"- [{r.kind}] {r.text[:120]}")
        return "\n".join(lines)

    # ── Inspect, Edit, Delete & Consolidate ─────────────────────────────
    def list_memories(
        self,
        kind: Optional[str] = None,
        memory_type: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[MemoryEntry]:
        clauses = ["(expires_at IS NULL OR expires_at > ?)"]
        params: List[Any] = [time.time()]
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if memory_type:
            clauses.append("memory_type = ?")
            params.append(memory_type)
        params.extend([limit, offset])

        sql = (
            "SELECT id, kind, memory_type, text, metadata, source, confidence, expires_at, created_at "
            f"FROM events WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ? OFFSET ?"
        )
        with self._lock:
            rows = self._connection.execute(sql, params).fetchall()
        return [
            MemoryEntry(
                id=int(r[0]),
                kind=str(r[1]),
                memory_type=str(r[2]),
                text=str(r[3]),
                metadata=json.loads(r[4] or "{}"),
                source=str(r[5]),
                confidence=float(r[6]),
                expires_at=float(r[7]) if r[7] is not None else None,
                created_at=str(r[8]),
            )
            for r in rows
        ]

    def edit_memory(self, memory_id: int, text: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None) -> bool:
        now = time.time()
        with self._lock:
            row = self._connection.execute(
                "SELECT kind, text, metadata FROM events WHERE id=? AND (expires_at IS NULL OR expires_at > ?)",
                (memory_id, now),
            ).fetchone()
            if not row:
                return False
            new_text = text[:2000] if text is not None else str(row[1])
            new_meta = json.dumps(metadata, ensure_ascii=False) if metadata is not None else str(row[2])
            emb_blob = pack_embedding(embed_text_local(f"{row[0]} {new_text}"))
            self._connection.execute(
                "UPDATE events SET text=?, metadata=?, embedding=? WHERE id=?",
                (new_text, new_meta, emb_blob, memory_id),
            )
            self._doc_cache.pop(memory_id, None)
            self._connection.commit()
            return True

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock:
            cur = self._connection.execute("DELETE FROM events WHERE id=?", (memory_id,))
            self._doc_cache.pop(memory_id, None)
            self._connection.commit()
            return cur.rowcount > 0

    def clear_memories(self, kind: Optional[str] = None) -> int:
        with self._lock:
            if kind:
                cur = self._connection.execute("DELETE FROM events WHERE kind=?", (kind,))
            else:
                cur = self._connection.execute("DELETE FROM events")
            self._doc_cache.clear()
            self._pending_access_counts.clear()
            self._connection.commit()
            return cur.rowcount

    def consolidate(self, similarity_threshold: float = 0.96) -> Dict[str, int]:
        """Purge expired records and deduplicate near-identical memories."""
        now = time.time()
        with self._lock:
            expired_cur = self._connection.execute(
                "DELETE FROM events WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (now,),
            )
            expired_removed = expired_cur.rowcount

            rows = self._connection.execute(
                "SELECT id, kind, text, embedding FROM events ORDER BY id DESC LIMIT 500"
            ).fetchall()

            kept_vecs: List[tuple[str, List[float]]] = []
            dup_ids: List[int] = []
            for row_id, kind, text, emb_blob in rows:
                vec = unpack_embedding(emb_blob) if emb_blob else embed_text_local(f"{kind} {text}")
                is_dup = any(
                    k == kind and cosine_similarity(vec, k_vec) >= similarity_threshold
                    for k, k_vec in kept_vecs
                )
                if is_dup:
                    dup_ids.append(int(row_id))
                else:
                    kept_vecs.append((str(kind), vec))

            if dup_ids:
                placeholders = ",".join("?" for _ in dup_ids)
                self._connection.execute(f"DELETE FROM events WHERE id IN ({placeholders})", dup_ids)
            self._connection.commit()

        return {"expired_removed": expired_removed, "duplicates_removed": len(dup_ids)}

    def export_fine_tuning_rows(self) -> Iterable[dict[str, Any]]:
        """Return explicitly exportable feedback rows; does not write or upload anything."""
        for record in self.context(limit=10_000):
            if record.kind in {"command", "outcome", "correction"}:
                yield {"kind": record.kind, "text": record.text, "metadata": record.metadata}

    def close(self) -> None:
        with self._lock:
            self._flush_access_counts_locked()
            self._connection.close()
