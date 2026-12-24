"""OpenRouter Adapter, Configuration, Error Handling, Streaming, and Security Tests."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

from config import _load_dotenv
from core.models import OpenAICompatibleAdapter
from core.security import redact_secrets


class _FakeHTTPResponse:
    def __init__(self, body_bytes: bytes, status: int = 200) -> None:
        self._buf = io.BytesIO(body_bytes)
        self.status = status

    def read(self) -> bytes:
        return self._buf.read()

    def __iter__(self):
        return iter(self._buf)

    def close(self) -> None:
        self._buf.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


@pytest.mark.unit
@pytest.mark.security
class TestOpenRouterAdapterAndSecurity(unittest.TestCase):
    def test_dotenv_loader_preserves_existing_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("TEST_OR_KEY=from_file\nTEST_OR_EXISTING=from_file\n", encoding="utf-8")
            with patch.dict(os.environ, {"TEST_OR_EXISTING": "from_os"}, clear=False):
                os.environ.pop("TEST_OR_KEY", None)
                _load_dotenv(env_file)
                self.assertEqual(os.environ.get("TEST_OR_KEY"), "from_file")
                self.assertEqual(os.environ.get("TEST_OR_EXISTING"), "from_os")

    def test_openrouter_headers_and_free_model_discovery(self) -> None:
        ad = OpenAICompatibleAdapter(base_url="https://openrouter.ai/api/v1", api_key="dummy-key-123")
        headers = ad._headers()
        self.assertEqual(headers["Authorization"], "Bearer dummy-key-123")
        self.assertEqual(headers["X-Title"], "J.A.R.V.I.S. 2.0")

        catalog = {
            "data": [
                {"id": "liquid/lfm-3-1.7b:free", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "~deprecated/alias:free", "pricing": {"prompt": "0", "completion": "0"}},
                {"id": "openai/gpt-4o", "pricing": {"prompt": "0.0025", "completion": "0.01"}},
            ]
        }
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(json.dumps(catalog).encode())):
            free = ad.find_free_models()
        self.assertEqual(free, ["liquid/lfm-3-1.7b:free"])

    def test_openrouter_success_and_sse_streaming(self) -> None:
        ad = OpenAICompatibleAdapter(base_url="https://openrouter.ai/api/v1", api_key="dummy-key-123")
        chat_payload = {
            "choices": [{"message": {"content": "OPENROUTER_OK"}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 4},
        }
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(json.dumps(chat_payload).encode())):
            resp = ad.generate("liquid/lfm-3-1.7b:free", [{"role": "user", "content": "hi"}])
        self.assertEqual(resp.text, "OPENROUTER_OK")
        self.assertEqual(resp.usage.total_tokens, 16)

        sse_data = (
            b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"world"}}]}\n\n'
            b"data: [DONE]\n\n"
        )
        with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(sse_data)):
            tokens = list(ad.stream("liquid/lfm-3-1.7b:free", [{"role": "user", "content": "hi"}]))
        self.assertEqual(tokens, ["Hello ", "world"])

    def test_openrouter_auth_401_404_429_and_timeout_handling(self) -> None:
        ad = OpenAICompatibleAdapter(base_url="https://openrouter.ai/api/v1", api_key="bad-key")

        for code, expected in [(401, "authentication failed"), (404, "unavailable or deprecated"), (429, "rate-limited")]:
            err = urllib.error.HTTPError("https://openrouter.ai/api/v1/chat/completions", code, "err", {}, None)
            with patch("urllib.request.urlopen", side_effect=err):
                with self.assertRaises(RuntimeError) as ctx:
                    ad.generate("liquid/lfm-3-1.7b:free", [{"role": "user", "content": "hi"}])
                self.assertIn(expected, str(ctx.exception))
                self.assertNotIn("bad-key", str(ctx.exception))

        with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(TimeoutError):
                ad.generate("liquid/lfm-3-1.7b:free", [{"role": "user", "content": "hi"}])

    def test_secret_redaction_never_leaks_api_key(self) -> None:
        red = redact_secrets({"JARVIS_OPENAI_API_KEY": "sk-or-v1-dummy-secret", "model": "liquid/lfm-3-1.7b:free"})
        self.assertEqual(red["JARVIS_OPENAI_API_KEY"], "***REDACTED***")
        self.assertEqual(red["model"], "liquid/lfm-3-1.7b:free")
