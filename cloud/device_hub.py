"""Cloud-side DeviceHub managing outbound WebSocket connections from local J.A.R.V.I.S. nodes."""
from __future__ import annotations

import asyncio
import secrets
import threading
import uuid
from typing import Any, Dict, List, Optional, Tuple

from cloud.db import CloudDatabase
from cloud.security import hash_token


class DeviceHub:
    """Tracks online Windows/local devices and dispatches authorized remote tasks."""

    def __init__(self, db: CloudDatabase) -> None:
        self.db = db
        self._connections: Dict[str, Tuple[str, Any]] = {}  # device_id -> (user_id, websocket)
        self._pending: Dict[str, asyncio.Future[Dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def register_device(self, user_id: str, device_name: str, capabilities: Optional[List[str]] = None) -> Tuple[str, str]:
        raw_token = secrets.token_urlsafe(32)
        did = self.db.register_device(user_id, device_name, hash_token(raw_token), capabilities or ["ollama", "gui"])
        return did, raw_token

    def authenticate(self, device_id: str, device_token: str) -> Optional[Dict[str, Any]]:
        return self.db.authenticate_device(device_id, hash_token(device_token))

    def attach(self, device_id: str, user_id: str, websocket: Any) -> None:
        with self._lock:
            self._connections[device_id] = (user_id, websocket)
        self.db.set_device_status(device_id, "online")

    def detach(self, device_id: str) -> None:
        with self._lock:
            self._connections.pop(device_id, None)
        self.db.set_device_status(device_id, "offline")

    def is_online(self, device_id: str, user_id: Optional[str] = None) -> bool:
        with self._lock:
            entry = self._connections.get(device_id)
        if not entry:
            return False
        if user_id is not None and entry[0] != user_id:
            return False
        return True

    def has_online_device(self, user_id: str) -> Optional[str]:
        with self._lock:
            for did, (uid, _) in self._connections.items():
                if uid == user_id:
                    return did
        return None

    def resolve_response(self, request_id: str, payload: Dict[str, Any]) -> None:
        fut = self._pending.pop(request_id, None)
        if fut is not None and not fut.done():
            fut.set_result(payload)

    async def dispatch_task(
        self,
        device_id: str,
        user_id: str,
        action: str,
        payload: Dict[str, Any],
        *,
        timeout_s: float = 20.0,
    ) -> Dict[str, Any]:
        with self._lock:
            entry = self._connections.get(device_id)
        if not entry or entry[0] != user_id:
            return {"ok": False, "error": "Target local device is offline or unauthorized."}

        ws = entry[1]
        req_id = uuid.uuid4().hex[:12]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Dict[str, Any]] = loop.create_future()
        self._pending[req_id] = fut

        try:
            await ws.send_json({"type": "task", "request_id": req_id, "action": action, "payload": payload})
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            self._pending.pop(req_id, None)
            return {"ok": False, "error": f"Local device '{device_id}' timed out after {timeout_s}s."}
        except Exception as exc:
            self._pending.pop(req_id, None)
            return {"ok": False, "error": f"Device dispatch failed: {exc}"}
