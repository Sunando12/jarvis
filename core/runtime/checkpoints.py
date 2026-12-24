"""SQLite WAL durable checkpoint store for agent tasks and crash recovery."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.runtime.models import AgentRole, TaskCheckpoint, TaskRecord, TaskState


class CheckpointStore:
    """Thread-safe SQLite store for durable task state and step checkpoints."""

    def __init__(self, db_path: Path | str = Path("data/runtime_checkpoints.sqlite3")) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._path, check_same_thread=False, timeout=15.0)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runtime_tasks (
                task_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                agent_role TEXT NOT NULL,
                state TEXT NOT NULL,
                priority INTEGER NOT NULL,
                correlation_id TEXT NOT NULL,
                attempt INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL,
                started_at REAL,
                finished_at REAL,
                result_json TEXT,
                error TEXT
            );
            CREATE TABLE IF NOT EXISTS task_checkpoints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                step_index INTEGER NOT NULL,
                state TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_checkpoints_task ON task_checkpoints(task_id, id DESC);
            """
        )
        self._conn.commit()

    def save_task(self, record: TaskRecord) -> None:
        result_json: Optional[str] = None
        if record.result is not None:
            try:
                result_json = json.dumps(record.result, default=str, ensure_ascii=False)
            except Exception:
                result_json = json.dumps(str(record.result))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO runtime_tasks (
                    task_id, name, agent_role, state, priority, correlation_id,
                    attempt, max_attempts, created_at, started_at, finished_at, result_json, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    state=excluded.state,
                    attempt=excluded.attempt,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at,
                    result_json=excluded.result_json,
                    error=excluded.error
                """,
                (
                    record.task_id,
                    record.name,
                    record.agent_role.value,
                    record.state.value,
                    record.priority,
                    record.correlation_id,
                    record.attempt,
                    record.max_attempts,
                    record.created_at,
                    record.started_at,
                    record.finished_at,
                    result_json,
                    record.error,
                ),
            )
            self._conn.commit()

    def load_task(self, task_id: str) -> Optional[TaskRecord]:
        with self._lock:
            row = self._conn.execute(
                "SELECT task_id, name, agent_role, state, priority, correlation_id, "
                "attempt, max_attempts, created_at, started_at, finished_at, result_json, error "
                "FROM runtime_tasks WHERE task_id=?",
                (task_id,),
            ).fetchone()
        if not row:
            return None
        return self._row_to_record(row)

    def list_recoverable_tasks(self) -> List[TaskRecord]:
        """Return tasks left in non-terminal active states (e.g., after an unexpected crash)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id, name, agent_role, state, priority, correlation_id, "
                "attempt, max_attempts, created_at, started_at, finished_at, result_json, error "
                "FROM runtime_tasks WHERE state IN ('queued', 'running', 'retrying', 'paused') "
                "ORDER BY priority ASC, created_at ASC"
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def save_checkpoint(
        self,
        task_id: str,
        step_index: int,
        state: TaskState,
        payload: Optional[Dict[str, Any]] = None,
    ) -> TaskCheckpoint:
        cp = TaskCheckpoint(
            task_id=task_id,
            step_index=step_index,
            state=state,
            payload=payload or {},
            created_at=time.time(),
        )
        with self._lock:
            self._conn.execute(
                "INSERT INTO task_checkpoints (task_id, step_index, state, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (cp.task_id, cp.step_index, cp.state.value, json.dumps(cp.payload, default=str), cp.created_at),
            )
            self._conn.commit()
        return cp

    def get_latest_checkpoint(self, task_id: str) -> Optional[TaskCheckpoint]:
        with self._lock:
            row = self._conn.execute(
                "SELECT task_id, step_index, state, payload_json, created_at "
                "FROM task_checkpoints WHERE task_id=? ORDER BY id DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        if not row:
            return None
        return TaskCheckpoint(
            task_id=row[0],
            step_index=int(row[1]),
            state=TaskState(row[2]),
            payload=json.loads(row[3] or "{}"),
            created_at=float(row[4]),
        )

    @staticmethod
    def _row_to_record(row: tuple) -> TaskRecord:
        res_val = None
        if row[11] is not None:
            try:
                res_val = json.loads(row[11])
            except Exception:
                res_val = row[11]
        return TaskRecord(
            task_id=row[0],
            name=row[1],
            agent_role=AgentRole(row[2]),
            state=TaskState(row[3]),
            priority=int(row[4]),
            correlation_id=row[5],
            attempt=int(row[6]),
            max_attempts=int(row[7]),
            created_at=float(row[8]),
            started_at=float(row[9]) if row[9] is not None else None,
            finished_at=float(row[10]) if row[10] is not None else None,
            result=res_val,
            error=row[12],
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()
