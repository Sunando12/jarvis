"""Outbound Windows Device Bridge Client connecting local J.A.R.V.I.S. to Cloud Backend.

Never exposes local Ollama or desktop ports to the public internet; initiates an
authenticated outbound WebSocket connection with automatic reconnection and
enforces local SecurityPolicyEngine + user confirmation before any sensitive action.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable, Dict, Optional

from core.security.policy import SecurityPolicyEngine

logger = logging.getLogger("jarvis.device_bridge")


class LocalDeviceBridgeClient:
    """Outbound WebSocket client for connecting a local Windows node to J.A.R.V.I.S. Cloud."""

    def __init__(
        self,
        cloud_ws_url: str,
        device_id: str,
        device_token: str,
        *,
        security_policy: Optional[SecurityPolicyEngine] = None,
        confirm_cb: Optional[Callable[[str], bool]] = None,
        task_executor: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
        heartbeat_interval_s: float = 20.0,
    ) -> None:
        self.cloud_ws_url = cloud_ws_url.rstrip("/")
        self.device_id = device_id
        self.device_token = device_token
        self.security_policy = security_policy or SecurityPolicyEngine(sandbox_mode=True)
        self.confirm_cb = confirm_cb or (lambda _prompt: False)
        self.task_executor = task_executor
        self.heartbeat_interval_s = heartbeat_interval_s
        self._stop = False

    def handle_remote_task(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and execute an inbound task from the cloud backend locally."""
        req_id = str(msg.get("request_id", ""))
        action = str(msg.get("action", ""))
        payload = dict(msg.get("payload", {}) or {})

        decision = self.security_policy.evaluate_tool(
            action,
            payload,
            actor="cloud_remote_dispatch",
            mode_allowed=True,
            correlation_id=req_id,
        )
        if not decision.allowed:
            return {"type": "task_result", "request_id": req_id, "ok": False, "error": decision.reason}

        if decision.requires_confirmation:
            approved = self.security_policy.authorize_with_consent(
                decision,
                f"Remote cloud request asks to run '{action}({payload})'. Allow?",
                self.confirm_cb,
                actor="cloud_remote_dispatch",
                action_name=f"remote:{action}",
                correlation_id=req_id,
            )
            if not approved:
                return {"type": "task_result", "request_id": req_id, "ok": False, "error": "Remote action declined by local user."}

        if self.task_executor is None:
            return {"type": "task_result", "request_id": req_id, "ok": False, "error": "No local executor attached."}

        try:
            res = self.task_executor(action, payload)
            return {"type": "task_result", "request_id": req_id, "ok": bool(res.get("ok", True)), "data": res}
        except Exception as exc:
            return {"type": "task_result", "request_id": req_id, "ok": False, "error": str(exc)}

    async def run_forever(self) -> None:
        """Connect outbound and reconnect with exponential backoff on interruption."""
        import websockets  # type: ignore

        backoff = 1.0
        uri = f"{self.cloud_ws_url}/ws/device/{self.device_id}"
        headers = {"Authorization": f"Bearer {self.device_token}"}

        while not self._stop:
            try:
                async with websockets.connect(uri, additional_headers=headers) as ws:
                    backoff = 1.0
                    logger.info(f"Connected outbound to cloud bridge as device '{self.device_id}'.")

                    async def _heartbeat() -> None:
                        while not self._stop:
                            await asyncio.sleep(self.heartbeat_interval_s)
                            await ws.send(json.dumps({"type": "heartbeat"}))

                    hb_task = asyncio.create_task(_heartbeat())
                    try:
                        async for raw in ws:
                            msg = json.loads(raw)
                            if msg.get("type") == "task":
                                result = self.handle_remote_task(msg)
                                await ws.send(json.dumps(result))
                    finally:
                        hb_task.cancel()
            except Exception as exc:
                if self._stop:
                    break
                logger.warning(f"Cloud bridge disconnected ({exc}); reconnecting in {backoff:.1f}s.")
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2.0)

    def stop(self) -> None:
        self._stop = True
