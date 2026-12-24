"""ModelOrchestrator: dynamic model selection, token accounting, retries, fallbacks, and structured validation."""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Type, TypeVar

from pydantic import BaseModel, ValidationError

from core.models.adapters import ModelAdapter, ModelResponse, OllamaAdapter, TokenUsage
from core.models.hybrid_router import HybridRouter, HybridRoutingMode, RoutingDecision
from core.models.registry import ModelCapabilityRegistry
from core.runtime.models import RetryPolicy

T = TypeVar("T", bound=BaseModel)


class ModelOrchestrator:
    """Coordinates provider-independent inference with capability-aware routing and accounting."""

    def __init__(
        self,
        registry: Optional[ModelCapabilityRegistry] = None,
        adapters: Optional[Dict[str, ModelAdapter]] = None,
        retry_policy: Optional[RetryPolicy] = None,
        hybrid_router: Optional[HybridRouter] = None,
    ) -> None:
        self.registry = registry or ModelCapabilityRegistry()
        self.adapters: Dict[str, ModelAdapter] = adapters or {"ollama": OllamaAdapter()}
        self.retry_policy = retry_policy or RetryPolicy(max_attempts=2, base_delay_s=0.2)
        self.hybrid_router = hybrid_router or HybridRouter(registry=self.registry)
        self._lock = threading.Lock()
        self._session_usage = TokenUsage()
        self._latency_history: Dict[str, List[float]] = {}
        self.last_actual_model: Optional[str] = None
        self.last_actual_provider: Optional[str] = None
        self.last_routing_decision: Optional[RoutingDecision] = None

    @staticmethod
    def estimate_tokens(messages: Sequence[Dict[str, Any]]) -> int:
        """Approximate token count (~4 chars/token) for context-window budgeting."""
        total_chars = sum(len(str(m.get("content", ""))) for m in messages)
        return max(1, total_chars // 4)

    def register_adapter(self, provider: str, adapter: ModelAdapter) -> None:
        with self._lock:
            self.adapters[provider] = adapter

    def select_model(
        self,
        messages: Sequence[Dict[str, Any]],
        *,
        tier: str = "fast",
        require_tools: bool = False,
        require_vision: bool = False,
        installed: Optional[Sequence[str]] = None,
        preferred_model: Optional[str] = None,
    ) -> Tuple[str, int]:
        """Select optimal model and bounded context window."""
        est_tokens = self.estimate_tokens(messages)
        min_ctx = max(2048, est_tokens + 1024)

        if preferred_model:
            cap = self.registry.get(preferred_model)
            ctx = min(cap.context_window, max(4096, min_ctx)) if cap else 4096
            return preferred_model, ctx

        cap = self.registry.select_best(
            tier=tier,
            require_tools=require_tools,
            require_vision=require_vision,
            min_context=min_ctx,
            installed=installed,
        )
        if cap:
            return cap.name, min(cap.context_window, max(4096, min_ctx))
        return "qwen2.5-coder:7b", 4096

    def generate(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: Optional[str] = None,
        fallback_models: Optional[Sequence[str]] = None,
        tier: str = "fast",
        tools: Optional[List[Dict[str, Any]]] = None,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> ModelResponse:
        """Execute inference with retries, fallback chain, latency tracking, and token accounting."""
        chosen_model, num_ctx = self.select_model(
            messages,
            tier=tier,
            require_tools=bool(tools),
            preferred_model=model,
        )
        candidates = [chosen_model]
        if fallback_models:
            for fb in fallback_models:
                if fb not in candidates:
                    candidates.append(fb)

        last_exc: Optional[Exception] = None
        for candidate in candidates:
            cap = self.registry.get(candidate)
            provider = cap.provider if cap else "ollama"
            adapter = self.adapters.get(provider) or next(iter(self.adapters.values()))

            for attempt in range(1, self.retry_policy.max_attempts + 1):
                if abort_event and abort_event.is_set():
                    raise InterruptedError("Model generation aborted.")
                try:
                    resp = adapter.generate(
                        candidate,
                        messages,
                        tools=tools,
                        num_ctx=num_ctx,
                        timeout_s=timeout_s,
                        abort_event=abort_event,
                    )
                    self.last_actual_model = resp.model or candidate
                    self.last_actual_provider = resp.provider or provider
                    self._record_stats(candidate, resp)
                    return resp
                except InterruptedError:
                    raise
                except Exception as exc:
                    last_exc = exc
                    if attempt < self.retry_policy.max_attempts:
                        time.sleep(self.retry_policy.compute_delay(attempt + 1))

        raise RuntimeError(f"All candidate models failed ({candidates}): {last_exc}")

    def stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        model: Optional[str] = None,
        fallback_models: Optional[Sequence[str]] = None,
        tier: str = "fast",
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> Iterable[str]:
        """Stream tokens from the selected adapter with fallback and latency tracking."""
        chosen_model, num_ctx = self.select_model(
            messages,
            tier=tier,
            preferred_model=model,
        )
        candidates = [chosen_model]
        if fallback_models:
            for fb in fallback_models:
                if fb not in candidates:
                    candidates.append(fb)

        last_exc: Optional[Exception] = None
        for candidate in candidates:
            if abort_event and abort_event.is_set():
                return
            cap = self.registry.get(candidate)
            provider = cap.provider if cap else "ollama"
            adapter = self.adapters.get(provider) or next(iter(self.adapters.values()))
            t0 = time.perf_counter()
            yielded_any = False
            try:
                for token in adapter.stream(
                    candidate,
                    messages,
                    num_ctx=num_ctx,
                    timeout_s=timeout_s,
                    abort_event=abort_event,
                ):
                    yielded_any = True
                    yield token
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                self.last_actual_model = candidate
                self.last_actual_provider = provider
                self._record_stats(candidate, ModelResponse(text="", model=candidate, provider=provider, latency_ms=latency_ms))
                return
            except Exception as exc:
                last_exc = exc
                if yielded_any:
                    raise
                continue

        raise RuntimeError(f"All streaming candidate models failed ({candidates}): {last_exc}")

    def generate_structured(
        self,
        messages: List[Dict[str, Any]],
        schema_cls: Type[T],
        *,
        model: Optional[str] = None,
        tier: str = "fast",
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> T:
        """Generate and validate a Pydantic-structured output with one automatic repair retry."""
        schema_json = json.dumps(schema_cls.model_json_schema(), indent=2)
        augmented = list(messages) + [
            {
                "role": "system",
                "content": f"Respond ONLY with valid JSON matching this schema:\n{schema_json}",
            }
        ]
        resp = self.generate(augmented, model=model, tier=tier, timeout_s=timeout_s, abort_event=abort_event)
        try:
            return self._parse_structured(resp.text, schema_cls)
        except (ValidationError, json.JSONDecodeError, ValueError) as err:
            repair_msgs = augmented + [
                {"role": "assistant", "content": resp.text},
                {"role": "user", "content": f"Your JSON failed validation ({err}). Output ONLY valid JSON."},
            ]
            repaired = self.generate(repair_msgs, model=model, tier=tier, timeout_s=timeout_s, abort_event=abort_event)
            return self._parse_structured(repaired.text, schema_cls)

    @staticmethod
    def _parse_structured(raw_text: str, schema_cls: Type[T]) -> T:
        text = raw_text.strip()
        fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
        if fence:
            text = fence.group(1).strip()
        data = json.loads(text)
        return schema_cls.model_validate(data)

    def _record_stats(self, model: str, resp: ModelResponse) -> None:
        with self._lock:
            self._session_usage.prompt_tokens += resp.usage.prompt_tokens
            self._session_usage.completion_tokens += resp.usage.completion_tokens
            self.hybrid_router.record_cost(model, resp.usage.prompt_tokens, resp.usage.completion_tokens)
            hist = self._latency_history.setdefault(model, [])
            hist.append(resp.latency_ms)
            if len(hist) > 100:
                del hist[0]

    def generate_hybrid(
        self,
        messages: List[Dict[str, Any]],
        *,
        complexity: str = "fast",
        tools: Optional[List[Dict[str, Any]]] = None,
        privacy_sensitive: bool = False,
        contains_local_memory: bool = False,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> Tuple[ModelResponse, RoutingDecision]:
        """Select optimal local/cloud route via HybridRouter and execute with bounded fallback."""
        local_adapter = self.adapters.get("ollama")
        cloud_adapter = self.adapters.get("openai_compatible")
        local_ok = local_adapter is not None and (local_adapter.health_check() if hasattr(local_adapter, "health_check") else True)
        cloud_ok = cloud_adapter is not None and bool(getattr(cloud_adapter, "api_key", "mock"))
        decision = self.hybrid_router.select_route(
            messages,
            complexity=complexity,
            require_tools=bool(tools),
            privacy_sensitive=privacy_sensitive,
            contains_local_memory=contains_local_memory,
            local_available=local_ok,
            cloud_available=cloud_ok,
        )
        self.last_routing_decision = decision
        if self.hybrid_router.strict_provider and (decision.privacy_blocked_cloud or decision.budget_blocked_cloud or not decision.primary_model):
            raise RuntimeError(decision.reason)
        resp = self.generate(
            messages,
            model=decision.primary_model,
            fallback_models=decision.fallback_models,
            tier=complexity,
            tools=tools,
            timeout_s=timeout_s,
            abort_event=abort_event,
        )
        return resp, decision

    def stream_hybrid(
        self,
        messages: List[Dict[str, Any]],
        *,
        complexity: str = "fast",
        privacy_sensitive: bool = False,
        contains_local_memory: bool = False,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> Tuple[Iterable[str], RoutingDecision]:
        """Select optimal local/cloud route via HybridRouter and stream tokens."""
        local_adapter = self.adapters.get("ollama")
        cloud_adapter = self.adapters.get("openai_compatible")
        local_ok = local_adapter is not None and (local_adapter.health_check() if hasattr(local_adapter, "health_check") else True)
        cloud_ok = cloud_adapter is not None and bool(getattr(cloud_adapter, "api_key", "mock"))
        decision = self.hybrid_router.select_route(
            messages,
            complexity=complexity,
            privacy_sensitive=privacy_sensitive,
            contains_local_memory=contains_local_memory,
            local_available=local_ok,
            cloud_available=cloud_ok,
        )
        self.last_routing_decision = decision
        if self.hybrid_router.strict_provider and (decision.privacy_blocked_cloud or decision.budget_blocked_cloud or not decision.primary_model):
            raise RuntimeError(decision.reason)
        stream_iter = self.stream(
            messages,
            model=decision.primary_model,
            fallback_models=decision.fallback_models,
            tier=complexity,
            timeout_s=timeout_s,
            abort_event=abort_event,
        )
        return stream_iter, decision

    def get_session_usage(self) -> TokenUsage:
        with self._lock:
            return TokenUsage(self._session_usage.prompt_tokens, self._session_usage.completion_tokens)

    def get_average_latency_ms(self, model: str) -> Optional[float]:
        with self._lock:
            hist = self._latency_history.get(model)
            if not hist:
                return None
            return round(sum(hist) / len(hist), 2)
