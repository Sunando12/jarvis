"""Cloud-persistent SQLite WAL database with migrations, user isolation, and export/delete."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class CloudDatabase:
    """Thread-safe SQLite WAL database for multi-device cloud J.A.R.V.I.S. state."""

    SCHEMA_VERSION = 1

    def __init__(self, db_path: Path | str = Path("data/cloud_jarvis.sqlite3")) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=15.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    device_name TEXT NOT NULL DEFAULT 'web',
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS devices (
                    device_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    device_name TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'offline',
                    last_heartbeat REAL NOT NULL DEFAULT 0.0,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL DEFAULT 'New Conversation',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    provider TEXT NOT NULL DEFAULT '',
                    is_local INTEGER NOT NULL DEFAULT 0,
                    correlation_id TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cloud_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL,
                    memory_type TEXT NOT NULL DEFAULT 'episodic',
                    text TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    source TEXT NOT NULL DEFAULT 'cloud_sync',
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS user_preferences (
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (user_id, key)
                );
                CREATE TABLE IF NOT EXISTS usage_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    model TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    correlation_id TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                """
            )
            row = self._conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            cur_v = int(row["v"]) if row and row["v"] is not None else 0
            if cur_v < self.SCHEMA_VERSION:
                self._conn.execute(
                    "INSERT OR REPLACE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    (self.SCHEMA_VERSION, time.time()),
                )
            self._conn.commit()

    # ── Users & Sessions ────────────────────────────────────────────────
    def create_user(self, username: str, password_hash: str) -> str:
        uid = uuid.uuid4().hex
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO users(id, username, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (uid, username.strip().lower(), password_hash, now),
            )
            self._conn.commit()
        return uid

    def get_user_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, password_hash, created_at FROM users WHERE username=?",
                (username.strip().lower(),),
            ).fetchone()
        return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, username, created_at FROM users WHERE id=?",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def create_session(self, token_hash: str, user_id: str, device_name: str, ttl_seconds: float) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions(token_hash, user_id, device_name, created_at, expires_at, revoked) "
                "VALUES (?, ?, ?, ?, ?, 0)",
                (token_hash, user_id, device_name, now, now + ttl_seconds),
            )
            self._conn.commit()

    def get_session(self, token_hash: str) -> Optional[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT s.token_hash, s.user_id, s.device_name, s.expires_at, s.revoked, u.username "
                "FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash=? AND s.revoked=0 AND s.expires_at > ?",
                (token_hash, now),
            ).fetchone()
        return dict(row) if row else None

    def revoke_session(self, token_hash: str) -> bool:
        with self._lock:
            cur = self._conn.execute("UPDATE sessions SET revoked=1 WHERE token_hash=?", (token_hash,))
            self._conn.commit()
            return cur.rowcount > 0

    # ── Conversations & Messages ────────────────────────────────────────
    def create_conversation(self, user_id: str, title: str = "New Conversation", conv_id: Optional[str] = None) -> str:
        cid = conv_id or uuid.uuid4().hex[:16]
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO conversations(id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (cid, user_id, title[:120], now, now),
            )
            self._conn.commit()
        return cid

    def get_conversation(self, conv_id: str, user_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, user_id, title, created_at, updated_at FROM conversations WHERE id=? AND user_id=?",
                (conv_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def list_conversations(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, created_at, updated_at FROM conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_conversation(self, conv_id: str, user_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (conv_id, user_id))
            self._conn.commit()
            return cur.rowcount > 0

    def add_message(
        self,
        conversation_id: str,
        user_id: str,
        role: str,
        content: str,
        *,
        model: str = "",
        provider: str = "",
        is_local: bool = False,
        correlation_id: str = "",
    ) -> int:
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages(conversation_id, user_id, role, content, model, provider, is_local, correlation_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (conversation_id, user_id, role, content, model, provider, 1 if is_local else 0, correlation_id, now),
            )
            self._conn.execute("UPDATE conversations SET updated_at=? WHERE id=? AND user_id=?", (now, conversation_id, user_id))
            self._conn.commit()
            return int(cur.lastrowid)

    def get_messages(self, conversation_id: str, user_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, role, content, model, provider, is_local, correlation_id, created_at "
                "FROM messages WHERE conversation_id=? AND user_id=? ORDER BY id ASC LIMIT ?",
                (conversation_id, user_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── Devices ─────────────────────────────────────────────────────────
    def register_device(self, user_id: str, device_name: str, token_hash: str, capabilities: List[str]) -> str:
        did = uuid.uuid4().hex[:16]
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO devices(device_id, user_id, device_name, token_hash, capabilities_json, status, last_heartbeat, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'offline', 0.0, ?)",
                (did, user_id, device_name[:80], token_hash, json.dumps(capabilities), now),
            )
            self._conn.commit()
        return did

    def authenticate_device(self, device_id: str, token_hash: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT device_id, user_id, device_name, capabilities_json, status, last_heartbeat "
                "FROM devices WHERE device_id=? AND token_hash=?",
                (device_id, token_hash),
            ).fetchone()
        return dict(row) if row else None

    def set_device_status(self, device_id: str, status: str) -> None:
        now = time.time()
        with self._lock:
            self._conn.execute(
                "UPDATE devices SET status=?, last_heartbeat=? WHERE device_id=?",
                (status, now, device_id),
            )
            self._conn.commit()

    def list_devices(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT device_id, device_name, capabilities_json, status, last_heartbeat, created_at "
                "FROM devices WHERE user_id=? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["capabilities"] = json.loads(d.pop("capabilities_json") or "[]")
            out.append(d)
        return out

    # ── Cloud Memory, Preferences, Usage, Export/Delete ─────────────────
    def add_cloud_memory(
        self,
        user_id: str,
        kind: str,
        text: str,
        *,
        memory_type: str = "episodic",
        metadata: Optional[Dict[str, Any]] = None,
        source: str = "cloud_sync",
    ) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO cloud_memories(user_id, kind, memory_type, text, metadata_json, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, kind, memory_type, text[:2000], json.dumps(metadata or {}), source, time.time()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_cloud_memories(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, kind, memory_type, text, metadata_json, source, created_at "
                "FROM cloud_memories WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "kind": r["kind"],
                "memory_type": r["memory_type"],
                "text": r["text"],
                "metadata": json.loads(r["metadata_json"] or "{}"),
                "source": r["source"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def delete_cloud_memory(self, user_id: str, memory_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM cloud_memories WHERE id=? AND user_id=?", (memory_id, user_id))
            self._conn.commit()
            return cur.rowcount > 0

    def set_preference(self, user_id: str, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO user_preferences(user_id, key, value, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (user_id, key, value, time.time()),
            )
            self._conn.commit()

    def get_preferences(self, user_id: str) -> Dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM user_preferences WHERE user_id=?", (user_id,)).fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}

    def record_usage(
        self,
        user_id: str,
        model: str,
        provider: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        correlation_id: str = "",
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO usage_ledger(user_id, model, provider, prompt_tokens, completion_tokens, cost_usd, latency_ms, correlation_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, model, provider, prompt_tokens, completion_tokens, cost_usd, latency_ms, correlation_id, time.time()),
            )
            self._conn.commit()

    def get_usage_summary(self, user_id: str) -> Dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS requests, COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS total_tokens, "
                "COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd, COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms "
                "FROM usage_ledger WHERE user_id=?",
                (user_id,),
            ).fetchone()
        return dict(row) if row else {"requests": 0, "total_tokens": 0, "total_cost_usd": 0.0, "avg_latency_ms": 0.0}

    def export_user_data(self, user_id: str) -> Dict[str, Any]:
        user = self.get_user_by_id(user_id)
        convs = self.list_conversations(user_id, limit=500)
        for c in convs:
            c["messages"] = self.get_messages(c["id"], user_id, limit=500)
        return {
            "user": user,
            "preferences": self.get_preferences(user_id),
            "conversations": convs,
            "cloud_memories": self.list_cloud_memories(user_id, limit=1000),
            "devices": self.list_devices(user_id),
            "usage": self.get_usage_summary(user_id),
        }

    def delete_user_data(self, user_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM cloud_memories WHERE user_id=?", (user_id,))
            self._conn.execute("DELETE FROM conversations WHERE user_id=?", (user_id,))
            self._conn.execute("DELETE FROM user_preferences WHERE user_id=?", (user_id,))
            self._conn.execute("DELETE FROM usage_ledger WHERE user_id=?", (user_id,))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
