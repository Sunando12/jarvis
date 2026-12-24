"""Provider-independent model adapters (Ollama, OpenAI-compatible local/remote)."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class ModelResponse:
    text: str
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    model: str = ""
    provider: str = ""
    latency_ms: float = 0.0
    usage: TokenUsage = field(default_factory=TokenUsage)
    raw: Dict[str, Any] = field(default_factory=dict)


class ModelAdapter(ABC):
    """Abstract inference adapter for provider-independent orchestration."""

    provider_name: str = "base"

    @abstractmethod
    def generate(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> ModelResponse:
        raise NotImplementedError

    @abstractmethod
    def stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> Iterable[str]:
        raise NotImplementedError

    @abstractmethod
    def health_check(self, timeout_s: float = 2.0) -> bool:
        raise NotImplementedError


class OllamaAdapter(ModelAdapter):
    """Adapter for local Ollama HTTP API (/api/chat)."""

    provider_name = "ollama"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        urlopen_fn: Optional[Any] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._urlopen_fn = urlopen_fn

    def _open(self, req: Any, timeout: float) -> Any:
        opener = self._urlopen_fn or urllib.request.urlopen
        return opener(req, timeout=timeout)

    def health_check(self, timeout_s: float = 2.0) -> bool:
        try:
            with self._open(f"{self.base_url}/api/tags", timeout=timeout_s) as resp:
                return resp.status == 200
        except Exception:
            return False

    def generate(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> ModelResponse:
        if abort_event and abort_event.is_set():
            raise InterruptedError("Generation aborted.")

        payload: Dict[str, Any] = {
            "model": model,
            "stream": False,
            "messages": messages,
            "options": {"num_ctx": num_ctx},
        }
        if tools:
            payload["tools"] = tools

        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise RuntimeError(f"Cloud provider authentication failed (HTTP {exc.code}).") from exc
            if exc.code == 404:
                raise RuntimeError(f"Cloud model '{model}' unavailable or deprecated (HTTP 404).") from exc
            if exc.code == 429:
                raise RuntimeError(f"Cloud provider rate-limited (HTTP 429): {exc.reason}") from exc
            raise RuntimeError(f"Cloud provider HTTP {exc.code}: {exc.reason}") from exc
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        msg = data.get("message", {})
        usage = TokenUsage(
            prompt_tokens=int(data.get("prompt_eval_count", 0) or 0),
            completion_tokens=int(data.get("eval_count", 0) or 0),
        )
        return ModelResponse(
            text=str(msg.get("content", "")),
            tool_calls=list(msg.get("tool_calls", []) or []),
            model=model,
            provider=self.provider_name,
            latency_ms=latency_ms,
            usage=usage,
            raw=data,
        )

    def stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> Iterable[str]:
        payload: Dict[str, Any] = {
            "model": model,
            "stream": True,
            "messages": messages,
            "options": {"num_ctx": num_ctx},
        }
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with self._open(req, timeout=timeout_s) as resp:
            for raw_line in resp:
                if abort_event and abort_event.is_set():
                    resp.close()
                    return
                if not raw_line:
                    continue
                chunk = json.loads(raw_line.decode("utf-8"))
                tok = chunk.get("message", {}).get("content", "")
                if tok:
                    yield tok


class OpenAICompatibleAdapter(ModelAdapter):
    """Adapter for OpenAI-compatible local/remote servers (llama.cpp, vLLM, LM Studio, OpenAI)."""

    provider_name = "openai_compatible"

    def __init__(self, base_url: str = "http://127.0.0.1:8080/v1", api_key: Optional[str] = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if "openrouter.ai" in self.base_url.lower():
            headers["HTTP-Referer"] = "https://localhost/jarvis"
            headers["X-Title"] = "J.A.R.V.I.S. 2.0"
        return headers

    def list_models(self, timeout_s: float = 5.0) -> List[Dict[str, Any]]:
        """Fetch available model metadata from /models without exposing credentials."""
        req = urllib.request.Request(f"{self.base_url}/models", headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return list(data.get("data", []) or [])
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise RuntimeError(f"Cloud provider authentication failed (HTTP {exc.code}).") from exc
            raise RuntimeError(f"Cloud provider /models failed (HTTP {exc.code}).") from exc

    def find_free_models(self, timeout_s: float = 5.0) -> List[str]:
        """Return verified $0-cost model IDs from OpenRouter /models catalog."""
        models = self.list_models(timeout_s=timeout_s)
        free_ids: List[str] = []
        for m in models:
            mid = str(m.get("id", ""))
            if mid.startswith("~"):
                continue
            if mid and mid.endswith(":free"):
                free_ids.append(mid)
        return free_ids

    def health_check(self, timeout_s: float = 2.0) -> bool:
        try:
            req = urllib.request.Request(f"{self.base_url}/models", headers=self._headers())
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return resp.status == 200
        except Exception:
            return False

    def generate(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> ModelResponse:
        if abort_event and abort_event.is_set():
            raise InterruptedError("Generation aborted.")

        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools

        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
        )
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise RuntimeError(f"Cloud provider authentication failed (HTTP {exc.code}).") from exc
            if exc.code == 404:
                raise RuntimeError(f"Cloud model '{model}' unavailable or deprecated (HTTP 404).") from exc
            if exc.code == 429:
                raise RuntimeError(f"Cloud provider rate-limited (HTTP 429): {exc.reason}") from exc
            raise RuntimeError(f"Cloud provider HTTP {exc.code}: {exc.reason}") from exc
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message", {})
        usage_raw = data.get("usage", {})
        usage = TokenUsage(
            prompt_tokens=int(usage_raw.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage_raw.get("completion_tokens", 0) or 0),
        )
        return ModelResponse(
            text=str(msg.get("content", "") or ""),
            tool_calls=list(msg.get("tool_calls", []) or []),
            model=model,
            provider=self.provider_name,
            latency_ms=latency_ms,
            usage=usage,
            raw=data,
        )

    def stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        *,
        num_ctx: int = 4096,
        timeout_s: float = 60.0,
        abort_event: Optional[Any] = None,
    ) -> Iterable[str]:
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
        }
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=self._headers(),
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            for raw_line in resp:
                if abort_event and abort_event.is_set():
                    resp.close()
                    return
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    return
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta", {})
                tok = delta.get("content", "")
                if tok:
                    yield tok
