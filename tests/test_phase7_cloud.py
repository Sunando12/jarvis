"""Phase 7 Cloud Infrastructure, Auth, Isolation, WebSocket, and Device Bridge Tests."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Iterable, List
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.device_bridge_client import LocalDeviceBridgeClient
from core.models import (
    HybridRoutingMode,
    ModelAdapter,
    ModelCapability,
    ModelCapabilityRegistry,
    ModelOrchestrator,
    ModelResponse,
    TokenUsage,
)
from core.security import SecurityAuditLog, SecurityPolicyEngine


class _CloudStubAdapter(ModelAdapter):
    def __init__(self, provider_name: str = "openai_compatible", fail: bool = False) -> None:
        self.provider_name = provider_name
        self.fail = fail

    def health_check(self, timeout_s: float = 2.0) -> bool:
        return not self.fail

    def generate(self, model: str, messages: List[Dict[str, Any]], **kwargs: Any) -> ModelResponse:
        if self.fail:
            raise RuntimeError("provider unavailable")
        last_msg = messages[-1]["content"] if messages else ""
        return ModelResponse(
            text=f"cloud_echo:{last_msg}",
            model=model,
            provider=self.provider_name,
            latency_ms=5.0,
            usage=TokenUsage(10, 5),
        )

    def stream(self, model: str, messages: List[Dict[str, Any]], **kwargs: Any) -> Iterable[str]:
        for tok in ["Hello ", "from ", "cloud."]:
            yield tok


@pytest.mark.integration
@pytest.mark.security
class TestPhase7CloudBackend(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "cloud.sqlite3"
        reg = ModelCapabilityRegistry()
        reg.register(
            ModelCapability(
                name="liquid/lfm-3-1.7b:free",
                provider="openai_compatible",
                tier="fast",
                is_local=False,
                cost_per_1k_prompt_usd=0.0,
                cost_per_1k_completion_usd=0.0,
            )
        )
        self.orch = ModelOrchestrator(registry=reg, adapters={"openai_compatible": _CloudStubAdapter()})
        self.orch.hybrid_router.set_mode(HybridRoutingMode.CLOUD_FIRST)
        self.app = create_app(db_path=self.db_path, orchestrator=self.orch)
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.app.state.runtime.shutdown(wait=True)
        self.app.state.db.close()
        self._tmp.cleanup()

    def _register_and_login(self, username: str, password: str = "StrongPass123!", device: str = "web") -> str:
        r_reg = self.client.post("/api/v1/auth/register", json={"username": username, "password": password})
        self.assertEqual(r_reg.status_code, 201)
        r_log = self.client.post("/api/v1/auth/login", json={"username": username, "password": password, "device_name": device})
        self.assertEqual(r_log.status_code, 200)
        return r_log.json()["access_token"]

    def test_auth_unauthorized_and_multi_device_sessions(self) -> None:
        # Unauthorized blocked
        self.assertEqual(self.client.get("/api/v1/auth/me").status_code, 401)
        self.assertEqual(self.client.post("/api/v1/chat", json={"message": "hi"}).status_code, 401)

        tok_laptop = self._register_and_login("alice", device="laptop")
        tok_phone = self.client.post("/api/v1/auth/login", json={"username": "alice", "password": "StrongPass123!", "device_name": "iphone"}).json()["access_token"]

        self.assertEqual(self.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_laptop}"}).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_phone}"}).status_code, 200)

        # Logout laptop does not invalidate phone
        self.client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {tok_laptop}"})
        self.assertEqual(self.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_laptop}"}).status_code, 401)
        self.assertEqual(self.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok_phone}"}).status_code, 200)

        # Secret protection: raw token is never stored in DB
        raw_rows = self.app.state.db._conn.execute("SELECT token_hash FROM sessions").fetchall()
        for row in raw_rows:
            self.assertNotEqual(row["token_hash"], tok_phone)

    def test_conversation_persistence_user_isolation_and_memory_consent(self) -> None:
        tok_a = self._register_and_login("user_a")
        tok_b = self._register_and_login("user_b")

        # Chat works even when local laptop is offline
        r_chat = self.client.post(
            "/api/v1/chat",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"message": "Status report"},
        )
        self.assertEqual(r_chat.status_code, 200)
        data = r_chat.json()
        self.assertFalse(data["local_device_online"])
        self.assertEqual(data["reply"], "cloud_echo:Status report")
        conv_id = data["conversation_id"]

        # User B cannot access or delete User A's conversation
        self.assertEqual(
            self.client.get(f"/api/v1/conversations/{conv_id}/messages", headers={"Authorization": f"Bearer {tok_b}"}).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(f"/api/v1/conversations/{conv_id}", headers={"Authorization": f"Bearer {tok_b}"}).status_code,
            404,
        )

        # Memory sync requires explicit consent=True
        r_no = self.client.post(
            "/api/v1/memory/sync",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"consent": False, "items": [{"kind": "note", "text": "private"}]},
        )
        self.assertEqual(r_no.status_code, 403)

        r_yes = self.client.post(
            "/api/v1/memory/sync",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"consent": True, "items": [{"kind": "note", "text": "synced note"}]},
        )
        self.assertEqual(r_yes.status_code, 200)
        self.assertEqual(len(self.client.get("/api/v1/memory", headers={"Authorization": f"Bearer {tok_b}"}).json()["memories"]), 0)

        # Export & delete
        exp = self.client.get("/api/v1/account/export", headers={"Authorization": f"Bearer {tok_a}"}).json()
        self.assertEqual(len(exp["cloud_memories"]), 1)
        self.assertEqual(self.client.delete("/api/v1/account/data", headers={"Authorization": f"Bearer {tok_a}"}).status_code, 200)
        self.assertEqual(len(self.client.get("/api/v1/memory", headers={"Authorization": f"Bearer {tok_a}"}).json()["memories"]), 0)

    def test_websocket_chat_streaming_and_device_bridge(self) -> None:
        tok = self._register_and_login("ws_user")
        with self.client.websocket_connect(f"/ws/chat?token={tok}") as ws:
            ws.send_json({"type": "chat", "message": "Stream test"})
            tokens = []
            while True:
                msg = ws.receive_json()
                if msg["type"] == "token":
                    tokens.append(msg["token"])
                elif msg["type"] == "done":
                    break
            self.assertEqual("".join(tokens), "Hello from cloud.")

            ws.send_json({"type": "stop"})
            self.assertEqual(ws.receive_json()["type"], "stopped")

        # Device registration + WS connect/disconnect
        dev = self.client.post(
            "/api/v1/devices/register",
            headers={"Authorization": f"Bearer {tok}"},
            json={"device_name": "WindowsLaptop", "capabilities": ["ollama", "gui"]},
        ).json()
        with self.client.websocket_connect(f"/ws/device/{dev['device_id']}?token={dev['device_token']}") as dws:
            dws.send_json({"type": "heartbeat"})
            self.assertEqual(dws.receive_json()["type"], "heartbeat_ack")
            devs = self.client.get("/api/v1/devices", headers={"Authorization": f"Bearer {tok}"}).json()["devices"]
            self.assertEqual(devs[0]["status"], "online")

        # Disconnected -> offline, dispatch returns 503
        devs_after = self.client.get("/api/v1/devices", headers={"Authorization": f"Bearer {tok}"}).json()["devices"]
        self.assertEqual(devs_after[0]["status"], "offline")
        r_disp = self.client.post(
            f"/api/v1/devices/{dev['device_id']}/dispatch",
            headers={"Authorization": f"Bearer {tok}"},
            json={"action": "system_info", "payload": {}},
        )
        self.assertEqual(r_disp.status_code, 503)

    def test_frontend_ui_and_rate_limiting(self) -> None:
        html = self.client.get("/").text
        self.assertIn("viewport", html)
        self.assertIn("J.A.R.V.I.S. 2.0", html)

        # Auth rate limit (default 20/min) triggers 429
        with patch.dict(os.environ, {"JARVIS_AUTH_RATE_LIMIT": "2"}):
            app2 = create_app(db_path=Path(self._tmp.name) / "rl.sqlite3", orchestrator=self.orch)
            c2 = TestClient(app2)
            try:
                c2.post("/api/v1/auth/login", json={"username": "alice", "password": "wrongpassword"})
                c2.post("/api/v1/auth/login", json={"username": "alice", "password": "wrongpassword"})
                r3 = c2.post("/api/v1/auth/login", json={"username": "alice", "password": "wrongpassword"})
                self.assertEqual(r3.status_code, 429)
            finally:
                app2.state.runtime.shutdown(wait=True)
                app2.state.db.close()

    def test_local_device_bridge_security_policy(self) -> None:
        policy = SecurityPolicyEngine(sandbox_mode=True, audit_log=SecurityAuditLog(Path(self._tmp.name) / "a.jsonl"))
        bridge = LocalDeviceBridgeClient(
            "ws://127.0.0.1:8000",
            "dev-1",
            "tok-1",
            security_policy=policy,
            confirm_cb=lambda _: False,
            task_executor=lambda act, pay: {"ok": True},
        )
        # Sensitive remote action without confirmation is rejected fail-closed
        res = bridge.handle_remote_task({"request_id": "r1", "action": "open_command_prompt", "payload": {}})
        self.assertFalse(res["ok"])
        self.assertIn("declined", res["error"].lower())
