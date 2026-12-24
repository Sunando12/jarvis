"""Priority-scheduled, checkpointed agent task runtime with hierarchical cancellation."""
from __future__ import annotations

import concurrent.futures
import heapq
import itertools
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from core.runtime.checkpoints import CheckpointStore
from core.runtime.models import TaskRecord, TaskSpec, TaskState


class CancellationToken:
    """Hierarchical cooperative cancellation token."""

    def __init__(self, parent: Optional["CancellationToken"] = None) -> None:
        self._event = threading.Event()
        self._parent = parent
        self._children: List["CancellationToken"] = []
        self._lock = threading.Lock()
        if parent is not None:
            parent._register_child(self)

    def _register_child(self, child: "CancellationToken") -> None:
        with self._lock:
            self._children.append(child)
            if self._event.is_set():
                child.cancel()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            children = list(self._children)
        for child in children:
            child.cancel()

    def is_cancelled(self) -> bool:
        return self._event.is_set() or (self._parent is not None and self._parent.is_cancelled())

    def wait(self, timeout: Optional[float] = None) -> bool:
        return self._event.wait(timeout=timeout)

    def child(self) -> "CancellationToken":
        return CancellationToken(parent=self)


@dataclass
class TaskContext:
    """Execution context injected into every task handler."""
    spec: TaskSpec
    token: CancellationToken
    checkpoint_fn: Callable[[int, Dict[str, Any]], None]
    memory: Optional[Any] = None

    @property
    def correlation_id(self) -> str:
        return self.spec.correlation_id

    def checkpoint(self, step_index: int, payload: Optional[Dict[str, Any]] = None) -> None:
        self.checkpoint_fn(step_index, payload or {})

    def check_cancelled(self) -> None:
        if self.token.is_cancelled():
            raise InterruptedError(f"Task '{self.spec.name}' cancelled.")


TaskHandler = Callable[[TaskContext], Any]


class TaskHandle:
    """Caller handle to inspect, await, or cancel a submitted runtime task."""

    def __init__(self, record: TaskRecord, token: CancellationToken, done_event: threading.Event) -> None:
        self.task_id = record.task_id
        self.correlation_id = record.correlation_id
        self._record = record
        self._token = token
        self._done = done_event

    def cancel(self) -> None:
        self._token.cancel()

    def wait(self, timeout: Optional[float] = None) -> TaskRecord:
        self._done.wait(timeout=timeout)
        return self._record

    @property
    def state(self) -> TaskState:
        return self._record.state

    @property
    def record(self) -> TaskRecord:
        return self._record


class AgentRuntime:
    """Manages prioritized execution, retries, timeouts, checkpoints, and resource bounds."""

    def __init__(
        self,
        max_workers: int = 4,
        checkpoint_store: Optional[CheckpointStore] = None,
        memory_store: Optional[Any] = None,
    ) -> None:
        self.max_workers = max(1, max_workers)
        self.store = checkpoint_store or CheckpointStore()
        self.memory = memory_store
        self._root_token = CancellationToken()
        self._lock = threading.Lock()
        self._seq = itertools.count()
        self._queue: List[tuple[int, int, TaskSpec, TaskHandler, TaskRecord, CancellationToken, threading.Event]] = []
        self._handles: Dict[str, TaskHandle] = {}
        self._queue_not_empty = threading.Condition(self._lock)
        self._running = False
        self._dispatcher_thread: Optional[threading.Thread] = None
        self._pool: Optional[concurrent.futures.ThreadPoolExecutor] = None

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._root_token = CancellationToken()
            self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="JarvisAgent")
            self._dispatcher_thread = threading.Thread(target=self._dispatch_loop, daemon=True, name="JarvisRuntimeDispatcher")
            self._dispatcher_thread.start()

    def shutdown(self, wait: bool = True) -> None:
        self._root_token.cancel()
        with self._lock:
            self._running = False
            self._queue_not_empty.notify_all()
        if self._dispatcher_thread and self._dispatcher_thread.is_alive():
            self._dispatcher_thread.join(timeout=2.0)
        if self._pool:
            self._pool.shutdown(wait=wait, cancel_futures=not wait)
            self._pool = None

    def submit(
        self,
        spec: TaskSpec,
        handler: TaskHandler,
        parent_token: Optional[CancellationToken] = None,
    ) -> TaskHandle:
        if not self._running:
            self.start()

        token = (parent_token or self._root_token).child()
        record = TaskRecord(
            task_id=spec.task_id,
            name=spec.name,
            agent_role=spec.agent_role,
            state=TaskState.QUEUED,
            priority=spec.priority,
            correlation_id=spec.correlation_id,
            max_attempts=max(1, spec.retry_policy.max_attempts),
        )
        self.store.save_task(record)
        done_event = threading.Event()
        handle = TaskHandle(record, token, done_event)

        with self._lock:
            self._handles[spec.task_id] = handle
            heapq.heappush(self._queue, (spec.priority, next(self._seq), spec, handler, record, token, done_event))
            self._queue_not_empty.notify()
        return handle

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            handle = self._handles.get(task_id)
        if handle:
            handle.cancel()
            return True
        return False

    def cancel_all(self) -> None:
        self._root_token.cancel()
        with self._lock:
            self._root_token = CancellationToken()

    def get_task(self, task_id: str) -> Optional[TaskRecord]:
        with self._lock:
            handle = self._handles.get(task_id)
            if handle:
                return handle.record
        return self.store.load_task(task_id)

    def recover_incomplete_tasks(self) -> List[TaskRecord]:
        """Inspect persisted tasks that were interrupted by a prior shutdown/crash."""
        return self.store.list_recoverable_tasks()

    def _dispatch_loop(self) -> None:
        while True:
            with self._lock:
                while self._running and not self._queue:
                    self._queue_not_empty.wait(timeout=0.5)
                if not self._running and not self._queue:
                    return
                if not self._queue:
                    continue
                _, _, spec, handler, record, token, done_event = heapq.heappop(self._queue)
                pool = self._pool
            if pool is not None:
                pool.submit(self._execute_task, spec, handler, record, token, done_event)

    def _execute_task(
        self,
        spec: TaskSpec,
        handler: TaskHandler,
        record: TaskRecord,
        token: CancellationToken,
        done_event: threading.Event,
    ) -> None:
        record.started_at = time.time()
        try:
            for attempt in range(1, record.max_attempts + 1):
                if token.is_cancelled():
                    record.state = TaskState.CANCELLED
                    record.error = "Cancelled before execution"
                    break

                record.attempt = attempt
                record.state = TaskState.RUNNING
                self.store.save_task(record)
                self.store.save_checkpoint(spec.task_id, 0, TaskState.RUNNING, {"attempt": attempt})

                ctx = TaskContext(
                    spec=spec,
                    token=token,
                    checkpoint_fn=lambda idx, payload: self.store.save_checkpoint(
                        spec.task_id, idx, TaskState.RUNNING, payload
                    ),
                    memory=self.memory,
                )

                try:
                    result = self._run_with_timeout(handler, ctx, spec.timeout_s, token)
                    if token.is_cancelled():
                        record.state = TaskState.CANCELLED
                        record.error = "Cancelled during execution"
                        break
                    record.result = result
                    record.state = TaskState.COMPLETED
                    record.error = None
                    self.store.save_checkpoint(spec.task_id, 999, TaskState.COMPLETED, {"attempt": attempt})
                    break
                except TimeoutError as exc:
                    record.error = str(exc)
                    if attempt < record.max_attempts and not token.is_cancelled():
                        record.state = TaskState.RETRYING
                        self.store.save_task(record)
                        delay = spec.retry_policy.compute_delay(attempt + 1)
                        token.wait(timeout=delay)
                    else:
                        record.state = TaskState.TIMED_OUT
                except InterruptedError as exc:
                    record.state = TaskState.CANCELLED
                    record.error = str(exc)
                    break
                except Exception as exc:
                    record.error = str(exc)
                    if attempt < record.max_attempts and not token.is_cancelled():
                        record.state = TaskState.RETRYING
                        self.store.save_task(record)
                        delay = spec.retry_policy.compute_delay(attempt + 1)
                        token.wait(timeout=delay)
                    else:
                        record.state = TaskState.FAILED
        finally:
            record.finished_at = time.time()
            self.store.save_task(record)
            if self.memory is not None and hasattr(self.memory, "record"):
                try:
                    self.memory.record(
                        "runtime_task",
                        f"Task '{record.name}' finished with state={record.state.value}",
                        memory_type="episodic",
                        source=f"runtime:{record.agent_role.value}",
                        correlation_id=record.correlation_id,
                        task_id=record.task_id,
                        state=record.state.value,
                        attempt=record.attempt,
                    )
                except Exception:
                    pass
            done_event.set()

    @staticmethod
    def _run_with_timeout(
        handler: TaskHandler,
        ctx: TaskContext,
        timeout_s: float,
        token: CancellationToken,
    ) -> Any:
        result_box: Dict[str, Any] = {}
        err_box: Dict[str, BaseException] = {}
        finished = threading.Event()

        def _target() -> None:
            try:
                result_box["value"] = handler(ctx)
            except BaseException as exc:
                err_box["exc"] = exc
            finally:
                finished.set()

        worker = threading.Thread(target=_target, daemon=True)
        worker.start()
        deadline = time.monotonic() + max(0.05, timeout_s)
        while not finished.is_set():
            if token.is_cancelled():
                raise InterruptedError("Task cancelled.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Task '{ctx.spec.name}' exceeded timeout of {timeout_s}s.")
            finished.wait(timeout=min(0.05, remaining))

        if "exc" in err_box:
            raise err_box["exc"]
        return result_box.get("value")
