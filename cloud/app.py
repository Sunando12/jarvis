"""Production FastAPI Cloud Backend for J.A.R.V.I.S. 2.0 (/api/v1 + WebSockets)."""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

from cloud.db import CloudDatabase
from cloud.device_hub import DeviceHub
from cloud.security import CloudAuthService, SlidingWindowRateLimiter
from config import SETTINGS
from core.agents import AgentDispatcher
from core.models import (
    HybridRoutingMode,
    ModelCapability,
    ModelOrchestrator,
    OllamaAdapter,
    OpenAICompatibleAdapter,
)
from core.runtime import AgentRuntime, CancellationToken
from core.security import SecurityAuditLog, SecurityPolicyEngine
from core.telemetry import ErrorCategory, StageProfiler, classify_error


# ── Pydantic Request Schemas ────────────────────────────────────────────
class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)
    device_name: str = Field(default="web", max_length=64)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=16000)
    conversation_id: Optional[str] = None
    complexity: str = Field(default="fast", pattern="^(fast|heavy)$")
    privacy_sensitive: bool = False
    device_id: Optional[str] = None


class HybridModeRequest(BaseModel):
    mode: str = Field(..., pattern="^(local_first|cloud_first|automatic_hybrid|offline_only|manual)$")
    manual_model: Optional[str] = None


class MemorySyncItem(BaseModel):
    kind: str = Field(..., min_length=1, max_length=64)
    memory_type: str = Field(default="episodic", pattern="^(episodic|semantic|procedural|preference)$")
    text: str = Field(..., min_length=1, max_length=2000)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class MemorySyncRequest(BaseModel):
    consent: bool = False
    items: List[MemorySyncItem] = Field(default_factory=list, max_length=100)


class DeviceRegisterRequest(BaseModel):
    device_name: str = Field(..., min_length=1, max_length=64)
    capabilities: List[str] = Field(default_factory=lambda: ["ollama", "gui"])


class DeviceDispatchRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=64)
    payload: Dict[str, Any] = Field(default_factory=dict)


class VoiceSynthesizeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


def create_app(
    *,
    db_path: Optional[Path | str] = None,
    orchestrator: Optional[ModelOrchestrator] = None,
    allow_paid_fallback: bool = False,
) -> FastAPI:
    """Create and configure the J.A.R.V.I.S. 2.0 Cloud FastAPI application."""
    target_db = db_path or os.environ.get("JARVIS_CLOUD_DB", "data/cloud_jarvis.sqlite3")
    db = CloudDatabase(target_db)
    auth = CloudAuthService(db)
    device_hub = DeviceHub(db)

    auth_limiter = SlidingWindowRateLimiter(max_requests=int(os.environ.get("JARVIS_AUTH_RATE_LIMIT", "20")), window_seconds=60.0)
    api_limiter = SlidingWindowRateLimiter(max_requests=int(os.environ.get("JARVIS_API_RATE_LIMIT", "60")), window_seconds=60.0)

    if orchestrator is None:
        adapters: Dict[str, Any] = {}
        oai_url = (os.environ.get("JARVIS_OPENAI_BASE_URL", "") or getattr(SETTINGS, "openai_base_url", "")).strip()
        oai_key = os.environ.get("JARVIS_OPENAI_API_KEY", "").strip()
        if oai_url:
            adapters["openai_compatible"] = OpenAICompatibleAdapter(base_url=oai_url, api_key=oai_key or None)
        if os.environ.get("JARVIS_CLOUD_ENABLE_LOCAL_OLLAMA", "0") == "1":
            adapters["ollama"] = OllamaAdapter(base_url=SETTINGS.ollama_url)
        if not adapters:
            adapters["openai_compatible"] = OpenAICompatibleAdapter(
                base_url="https://openrouter.ai/api/v1",
                api_key=oai_key or None,
            )
        orchestrator = ModelOrchestrator(adapters=adapters)
        try:
            orchestrator.hybrid_router.set_mode(HybridRoutingMode(getattr(SETTINGS, "hybrid_mode", "cloud_first")))
            orchestrator.hybrid_router.max_session_cost_usd = float(getattr(SETTINGS, "max_session_cost_usd", 0.50))
        except Exception:
            orchestrator.hybrid_router.set_mode(HybridRoutingMode.CLOUD_FIRST)
        cloud_model = getattr(SETTINGS, "cloud_model", "liquid/lfm-3-1.7b:free").strip()
        if cloud_model and cloud_model != "auto_free":
            is_free = cloud_model.endswith(":free")
            orchestrator.registry.register(
                ModelCapability(
                    name=cloud_model,
                    provider="openai_compatible",
                    context_window=32768,
                    tier="fast" if is_free else "heavy",
                    is_local=False,
                    cost_per_1k_prompt_usd=0.0 if is_free else 0.002,
                    cost_per_1k_completion_usd=0.0 if is_free else 0.006,
                )
            )

    runtime = AgentRuntime(max_workers=4)
    runtime.start()
    security_policy = SecurityPolicyEngine(sandbox_mode=True, audit_log=SecurityAuditLog())
    dispatcher = AgentDispatcher(runtime=runtime, security_policy=security_policy)

    app = FastAPI(title="J.A.R.V.I.S. 2.0 Cloud API", version="2.0.0")
    app.state.db = db
    app.state.auth = auth
    app.state.device_hub = device_hub
    app.state.orchestrator = orchestrator
    app.state.runtime = runtime
    app.state.dispatcher = dispatcher
    app.state.allow_paid_fallback = allow_paid_fallback

    cors_raw = os.environ.get("JARVIS_CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000")
    cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    def _client_ip(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def _require_user(request: Request, authorization: Optional[str] = Header(default=None)) -> Dict[str, str]:
        user = auth.validate_bearer(authorization)
        if not user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session token.")
        ok, _ = api_limiter.allow(f"api:{user['user_id']}:{_client_ip(request)}")
        if not ok:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="API rate limit exceeded.")
        return user

    # ── UI & Health ─────────────────────────────────────────────────────
    @app.get("/", response_class=HTMLResponse)
    def serve_ui() -> HTMLResponse:
        ui_path = Path(__file__).resolve().parent / "static" / "index.html"
        if ui_path.exists():
            return HTMLResponse(ui_path.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>J.A.R.V.I.S. 2.0 Cloud API</h1>")

    @app.get("/health")
    @app.get("/api/v1/health")
    def health() -> Dict[str, Any]:
        hr = orchestrator.hybrid_router
        return {
            "status": "ok",
            "version": "2.0.0",
            "hybrid_mode": hr.mode.value,
            "cloud_configured": "openai_compatible" in orchestrator.adapters,
            "local_configured": "ollama" in orchestrator.adapters,
            "session_cost_usd": round(hr.session_cost_usd, 6),
            "max_session_cost_usd": hr.max_session_cost_usd,
        }

    # ── Authentication ──────────────────────────────────────────────────
    @app.post("/api/v1/auth/register", status_code=201)
    def register(req: RegisterRequest, request: Request) -> Dict[str, Any]:
        ok_rl, _ = auth_limiter.allow(f"reg:{_client_ip(request)}")
        if not ok_rl:
            raise HTTPException(status_code=429, detail="Too many registration attempts.")
        ok, res = auth.register(req.username, req.password)
        if not ok:
            raise HTTPException(status_code=400, detail=res)
        return {"ok": True, "user_id": res, "username": req.username.strip().lower()}

    @app.post("/api/v1/auth/login")
    def login(req: LoginRequest, request: Request) -> Dict[str, Any]:
        ok_rl, _ = auth_limiter.allow(f"login:{_client_ip(request)}")
        if not ok_rl:
            raise HTTPException(status_code=429, detail="Too many login attempts.")
        res = auth.login(req.username, req.password, device_name=req.device_name)
        if not res:
            raise HTTPException(status_code=401, detail="Invalid username or password.")
        token, uid = res
        return {"access_token": token, "token_type": "bearer", "user_id": uid, "username": req.username.strip().lower()}

    @app.post("/api/v1/auth/logout")
    def logout(authorization: Optional[str] = Header(default=None)) -> Dict[str, bool]:
        return {"ok": auth.logout(authorization)}

    @app.get("/api/v1/auth/me")
    def me(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, str]:
        return user

    # ── Hybrid Models & Modes ───────────────────────────────────────────
    @app.get("/api/v1/models")
    def list_models(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        caps = [
            {
                "name": c.name,
                "provider": c.provider,
                "is_local": c.is_local,
                "tier": c.tier,
                "context_window": c.context_window,
                "cost_per_1k_prompt_usd": c.cost_per_1k_prompt_usd,
            }
            for c in orchestrator.registry.list_models()
        ]
        return {"hybrid_mode": orchestrator.hybrid_router.mode.value, "models": caps}

    @app.post("/api/v1/hybrid/mode")
    def set_hybrid_mode(req: HybridModeRequest, user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        orchestrator.hybrid_router.set_mode(req.mode, manual_model=req.manual_model)
        db.set_preference(user["user_id"], "hybrid_mode", req.mode)
        return {"ok": True, "hybrid_mode": orchestrator.hybrid_router.mode.value}

    # ── Chat & Conversations ────────────────────────────────────────────
    def _execute_chat(user: Dict[str, str], req: ChatRequest) -> Dict[str, Any]:
        corr_id = uuid.uuid4().hex[:12]
        profiler = StageProfiler(correlation_id=corr_id)
        uid = user["user_id"]

        conv_id = req.conversation_id
        if conv_id:
            if not db.get_conversation(conv_id, uid):
                raise HTTPException(status_code=404, detail="Conversation not found.")
        else:
            conv_id = db.create_conversation(uid, title=req.message[:60])

        db.add_message(conv_id, uid, "user", req.message, correlation_id=corr_id)
        history = db.get_messages(conv_id, uid, limit=20)
        messages = [{"role": m["role"], "content": m["content"]} for m in history]

        local_online = device_hub.has_online_device(uid) is not None or ("ollama" in orchestrator.adapters)
        cloud_avail = "openai_compatible" in orchestrator.adapters

        with profiler.measure("hybrid_inference"):
            try:
                decision = orchestrator.hybrid_router.select_route(
                    messages,
                    complexity=req.complexity,
                    privacy_sensitive=req.privacy_sensitive,
                    local_available=("ollama" in orchestrator.adapters),
                    cloud_available=cloud_avail,
                )
                # Never silently switch to a paid model if primary is free/local
                primary_cap = orchestrator.registry.get(decision.primary_model)
                fallbacks = list(decision.fallback_models)
                if not allow_paid_fallback and primary_cap and (primary_cap.cost_per_1k_prompt_usd == 0.0):
                    fallbacks = [
                        fb for fb in fallbacks
                        if (orchestrator.registry.get(fb) is None or orchestrator.registry.get(fb).cost_per_1k_prompt_usd == 0.0)
                    ]

                resp = orchestrator.generate(
                    messages,
                    model=decision.primary_model,
                    fallback_models=fallbacks,
                    tier=req.complexity,
                    timeout_s=30.0,
                )
            except Exception as exc:
                profiler.flush(event_name="cloud_chat", request_text=req.message, ok=False, error_category=classify_error(exc))
                raise HTTPException(status_code=503, detail=f"Model inference unavailable: {exc}")

        cost_usd = orchestrator.hybrid_router.record_cost(resp.model, 0, 0)  # already recorded in _record_stats
        cap = orchestrator.registry.get(resp.model)
        if cap and not cap.is_local:
            cost_usd = (
                (resp.usage.prompt_tokens / 1000.0) * cap.cost_per_1k_prompt_usd
                + (resp.usage.completion_tokens / 1000.0) * cap.cost_per_1k_completion_usd
            )

        db.add_message(
            conv_id,
            uid,
            "assistant",
            resp.text,
            model=resp.model,
            provider=resp.provider,
            is_local=decision.is_local,
            correlation_id=corr_id,
        )
        db.record_usage(
            uid,
            resp.model,
            resp.provider,
            resp.usage.prompt_tokens,
            resp.usage.completion_tokens,
            cost_usd,
            resp.latency_ms,
            correlation_id=corr_id,
        )
        profiler.flush(event_name="cloud_chat", request_text=req.message, ok=True, model=resp.model)

        return {
            "conversation_id": conv_id,
            "reply": resp.text,
            "model": resp.model,
            "provider": resp.provider,
            "is_local": decision.is_local,
            "hybrid_mode": orchestrator.hybrid_router.mode.value,
            "local_device_online": local_online,
            "tokens": resp.usage.total_tokens,
            "latency_ms": resp.latency_ms,
            "correlation_id": corr_id,
        }

    @app.post("/api/v1/chat")
    def chat(req: ChatRequest, user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        return _execute_chat(user, req)

    @app.get("/api/v1/conversations")
    def list_conversations(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        return {"conversations": db.list_conversations(user["user_id"])}

    @app.get("/api/v1/conversations/{conv_id}/messages")
    def get_conversation_messages(conv_id: str, user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        if not db.get_conversation(conv_id, user["user_id"]):
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return {"messages": db.get_messages(conv_id, user["user_id"])}

    @app.delete("/api/v1/conversations/{conv_id}")
    def delete_conversation(conv_id: str, user: Dict[str, str] = Depends(_require_user)) -> Dict[str, bool]:
        if not db.delete_conversation(conv_id, user["user_id"]):
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return {"ok": True}

    # ── Cloud Memory & Data Ownership ───────────────────────────────────
    @app.post("/api/v1/memory/sync")
    def sync_memory(req: MemorySyncRequest, user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        if not req.consent:
            raise HTTPException(
                status_code=403,
                detail="Explicit user consent (consent=true) is required before syncing local memories to the cloud.",
            )
        ids = [
            db.add_cloud_memory(user["user_id"], it.kind, it.text, memory_type=it.memory_type, metadata=it.metadata)
            for it in req.items
        ]
        return {"ok": True, "synced_count": len(ids), "ids": ids}

    @app.get("/api/v1/memory")
    def list_cloud_memory(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        return {"memories": db.list_cloud_memories(user["user_id"])}

    @app.delete("/api/v1/memory/{memory_id}")
    def delete_cloud_memory(memory_id: int, user: Dict[str, str] = Depends(_require_user)) -> Dict[str, bool]:
        if not db.delete_cloud_memory(user["user_id"], memory_id):
            raise HTTPException(status_code=404, detail="Memory not found.")
        return {"ok": True}

    @app.get("/api/v1/account/export")
    def export_account_data(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        return db.export_user_data(user["user_id"])

    @app.delete("/api/v1/account/data")
    def delete_account_data(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, bool]:
        db.delete_user_data(user["user_id"])
        return {"ok": True}

    # ── Usage & Cost Monitoring ─────────────────────────────────────────
    @app.get("/api/v1/usage")
    def get_usage(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        summary = db.get_usage_summary(user["user_id"])
        hr = orchestrator.hybrid_router
        limit = hr.max_session_cost_usd
        ratio = (hr.session_cost_usd / limit) if limit > 0 else 0.0
        return {
            **summary,
            "session_cost_usd": round(hr.session_cost_usd, 6),
            "max_session_cost_usd": limit,
            "budget_warning": ratio >= 0.8,
        }

    # ── Local Device Registration & Remote Dispatch ─────────────────────
    @app.post("/api/v1/devices/register", status_code=201)
    def register_device(req: DeviceRegisterRequest, user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        did, dev_token = device_hub.register_device(user["user_id"], req.device_name, req.capabilities)
        return {"device_id": did, "device_token": dev_token, "device_name": req.device_name}

    @app.get("/api/v1/devices")
    def list_devices(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        return {"devices": db.list_devices(user["user_id"])}

    @app.post("/api/v1/devices/{device_id}/dispatch")
    async def dispatch_to_device(
        device_id: str,
        req: DeviceDispatchRequest,
        user: Dict[str, str] = Depends(_require_user),
    ) -> Dict[str, Any]:
        if not device_hub.is_online(device_id, user_id=user["user_id"]):
            raise HTTPException(status_code=503, detail="Target local device is offline or not owned by user.")
        return await device_hub.dispatch_task(device_id, user["user_id"], req.action, req.payload)

    # ── Modular Cloud Voice Endpoints ───────────────────────────────────
    @app.post("/api/v1/voice/transcribe")
    def voice_transcribe(user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        return {"ok": False, "detail": "Cloud STT provider not configured; use browser Web Speech API or attach an STT adapter."}

    @app.post("/api/v1/voice/synthesize")
    def voice_synthesize(req: VoiceSynthesizeRequest, user: Dict[str, str] = Depends(_require_user)) -> Dict[str, Any]:
        return {"ok": True, "mode": "browser_tts", "text": req.text}

    # ── WebSockets: Streaming Chat & Device Bridge ──────────────────────
    @app.websocket("/ws/chat")
    async def ws_chat(websocket: WebSocket) -> None:
        token = websocket.query_params.get("token", "")
        user = auth.validate_bearer(f"Bearer {token}")
        if not user:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        active_abort = threading.Event()
        try:
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                if msg.get("type") == "stop":
                    active_abort.set()
                    await websocket.send_json({"type": "stopped"})
                    continue
                if msg.get("type") == "chat":
                    active_abort.clear()
                    text = str(msg.get("message", "")).strip()
                    if not text:
                        await websocket.send_json({"type": "error", "detail": "Empty message."})
                        continue
                    uid = user["user_id"]
                    conv_id = msg.get("conversation_id") or db.create_conversation(uid, title=text[:60])
                    db.add_message(conv_id, uid, "user", text)
                    history = db.get_messages(conv_id, uid, limit=20)
                    messages = [{"role": m["role"], "content": m["content"]} for m in history]

                    decision = orchestrator.hybrid_router.select_route(
                        messages,
                        complexity=str(msg.get("complexity", "fast")),
                        local_available=("ollama" in orchestrator.adapters),
                        cloud_available=("openai_compatible" in orchestrator.adapters),
                    )
                    chunks: List[str] = []
                    try:
                        for tok in orchestrator.stream(
                            messages,
                            model=decision.primary_model,
                            fallback_models=decision.fallback_models,
                            abort_event=active_abort,
                        ):
                            if active_abort.is_set():
                                break
                            chunks.append(tok)
                            await websocket.send_json({"type": "token", "token": tok, "model": decision.primary_model, "is_local": decision.is_local})
                        full_reply = "".join(chunks)
                        db.add_message(conv_id, uid, "assistant", full_reply, model=decision.primary_model, is_local=decision.is_local)
                        await websocket.send_json({"type": "done", "conversation_id": conv_id, "model": decision.primary_model, "is_local": decision.is_local})
                    except Exception as exc:
                        await websocket.send_json({"type": "error", "detail": str(exc)})
        except WebSocketDisconnect:
            active_abort.set()

    @app.websocket("/ws/device/{device_id}")
    async def ws_device(websocket: WebSocket, device_id: str) -> None:
        auth_header = websocket.headers.get("authorization", "")
        raw_tok = auth_header.split(" ", 1)[1].strip() if auth_header.lower().startswith("bearer ") else websocket.query_params.get("token", "")
        dev = device_hub.authenticate(device_id, raw_tok)
        if not dev:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        device_hub.attach(device_id, dev["user_id"], websocket)
        try:
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                mtype = msg.get("type")
                if mtype == "heartbeat":
                    db.set_device_status(device_id, "online")
                    await websocket.send_json({"type": "heartbeat_ack"})
                elif mtype == "task_result":
                    device_hub.resolve_response(str(msg.get("request_id", "")), msg)
        except WebSocketDisconnect:
            device_hub.detach(device_id)

    return app


app = create_app()
