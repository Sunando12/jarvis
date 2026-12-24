"""Tests for real-world J.A.R.V.I.S. 2.0 capabilities: Vision, Spotify, Routing, Security, Voice."""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from voice.wake_parser import WakeWordParser
from core.contracts import ActionResult
from core.integrations.spotify import SpotifyAuthManager, SpotifyClient
from core.security.policy import SecurityPolicyEngine
from gui_controller import GUIController
from intent_router import IntentRouter
from tools.registry import ToolRegistry
from vision.screen_analyzer import ScreenAnalyzer


# =========================================================================
# PHASE A: SCREEN CAPTURE & VISION
# =========================================================================


@pytest.mark.integration
def test_real_primary_monitor_screenshot_capture(tmp_path):
    """Real Windows screenshot capture (not mocked) produces a valid JPEG file."""
    analyzer = ScreenAnalyzer()
    out_file = tmp_path / "screen.jpg"
    res = analyzer.capture_screenshot(save_path=str(out_file), require_consent=False)
    assert res.ok is True
    assert out_file.exists()
    raw = out_file.read_bytes()
    assert len(raw) > 1000
    assert raw[:2] == b"\xff\xd8"  # JPEG magic bytes
    assert res.data["bytes"] == len(raw)


@pytest.mark.integration
def test_real_monitor_enumeration_and_selection():
    """Real Win32 EnumDisplayMonitors returns >= 1 monitor and rejects out-of-range index."""
    analyzer = ScreenAnalyzer()
    monitors = analyzer.list_monitors()
    assert len(monitors) >= 1
    assert monitors[0]["width"] > 0 and monitors[0]["height"] > 0

    bad = analyzer.capture_screenshot(monitor_index=999, require_consent=False)
    assert bad.ok is False
    assert "out of range" in bad.message.lower()


@pytest.mark.unit
def test_window_capture_missing_window_returns_error():
    analyzer = ScreenAnalyzer()
    res = analyzer.capture_screenshot(window_title="__nonexistent_window_title_12345__", require_consent=False)
    assert res.ok is False


@pytest.mark.unit
def test_screen_capture_privacy_consent_guard():
    analyzer = ScreenAnalyzer()
    res = analyzer.capture_screenshot(require_consent=True, confirm_cb=lambda _msg: False)
    assert res.ok is False
    assert "consent" in res.message.lower()


@pytest.mark.unit
def test_analyze_screen_distinguishes_missing_vision_model_from_uia(monkeypatch):
    """When no vision model is installed in Ollama, visual_understanding must be False."""
    analyzer = ScreenAnalyzer()
    monkeypatch.setattr(analyzer, "capture_screen_bytes", lambda **_kw: b"\xff\xd8fakejpeg")
    monkeypatch.setattr(analyzer, "detect_installed_vision_model", lambda: None)
    monkeypatch.setattr(analyzer, "extract_ui_context", lambda *_a, **_kw: {"window_title": "Editor", "control_count": 3, "controls": []})

    res = analyzer.analyze_screen("What is on my screen?", require_consent=False)
    assert res.ok is False
    assert res.data["visual_understanding"] is False
    assert res.data["ui_context"]["window_title"] == "Editor"
    assert "no multimodal vision model" in res.message.lower()


@pytest.mark.unit
def test_analyze_screen_uses_detected_vision_model(monkeypatch):
    """Mocked vision-capable Ollama model returns visual_understanding=True + answer."""
    analyzer = ScreenAnalyzer()
    monkeypatch.setattr(analyzer, "capture_screen_bytes", lambda **_kw: b"\xff\xd8fakejpeg")
    monkeypatch.setattr(analyzer, "detect_installed_vision_model", lambda: "llava:latest")
    monkeypatch.setattr(analyzer, "extract_ui_context", lambda *_a, **_kw: {"window_title": "Browser", "control_count": 1, "controls": []})

    fake_resp = MagicMock()
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.read.return_value = json.dumps({"response": "A browser window showing documentation."}).encode("utf-8")

    with patch("urllib.request.urlopen", return_value=fake_resp):
        res = analyzer.analyze_screen("What is on my screen?", require_consent=False)

    assert res.ok is True
    assert res.data["visual_understanding"] is True
    assert res.data["model"] == "llava:latest"
    assert "documentation" in res.message.lower()


# =========================================================================
# PHASE B: SPOTIFY OAUTH & WEB API (MOCKED HTTP)
# =========================================================================


def _make_fake_http_response(payload: dict | None, status: int = 200):
    raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
    resp = MagicMock()
    resp.status = status
    resp.__enter__.return_value = resp
    resp.read.return_value = raw
    return resp


@pytest.mark.unit
def test_spotify_pkce_auth_url_and_consent(tmp_path):
    auth = SpotifyAuthManager(client_id="test-client-id", token_path=tmp_path / "tokens.json")
    declined = auth.build_auth_url(confirm_cb=lambda _p: False)
    assert declined.ok is False
    assert declined.data["error_code"] == "USER_DECLINED"

    approved = auth.build_auth_url(confirm_cb=lambda _p: True)
    assert approved.ok is True
    assert "accounts.spotify.com/authorize" in approved.data["auth_url"]
    assert "code_challenge_method=S256" in approved.data["auth_url"]
    assert len(approved.data["code_verifier"]) > 20


@pytest.mark.unit
def test_spotify_code_exchange_and_playback_controls(tmp_path):
    token_path = tmp_path / "tokens.json"
    auth = SpotifyAuthManager(client_id="test-client-id", token_path=token_path)

    token_resp = _make_fake_http_response(
        {"access_token": "tok_123", "refresh_token": "ref_456", "expires_in": 3600, "scope": "user-modify-playback-state"}
    )
    with patch("urllib.request.urlopen", return_value=token_resp):
        ex = auth.exchange_code("auth_code_1", "verifier_1")
    assert ex.ok is True
    assert auth.has_valid_token() is True
    assert token_path.exists()

    client = SpotifyClient(auth)

    search_payload = {"tracks": {"items": [{"uri": "spotify:track:abc", "name": "Believer", "artists": [{"name": "Imagine Dragons"}]}]}}
    devices_payload = {"devices": [{"id": "dev_1", "name": "My Laptop", "is_active": True}]}
    state_payload = {
        "is_playing": True,
        "item": {"name": "Believer", "artists": [{"name": "Imagine Dragons"}]},
        "device": {"name": "My Laptop", "volume_percent": 55},
    }

    with patch(
        "urllib.request.urlopen",
        side_effect=[
            _make_fake_http_response(search_payload),
            _make_fake_http_response(devices_payload),
            _make_fake_http_response(None, status=204),
            _make_fake_http_response(state_payload),
            _make_fake_http_response(None, status=204),
            _make_fake_http_response(None, status=204),
        ],
    ):
        play_res = client.play(query="Believer")
        status_res = client.get_playback_state()
        pause_res = client.pause()
        vol_res = client.set_volume(70)

    assert play_res.ok is True
    assert "Believer" in play_res.message
    assert status_res.ok is True
    assert status_res.data["is_playing"] is True
    assert pause_res.ok is True
    assert vol_res.ok is True
    assert vol_res.data["volume_percent"] == 70


@pytest.mark.unit
@pytest.mark.parametrize(
    "status_code,expected_code",
    [
        (403, "PREMIUM_REQUIRED"),
        (404, "NO_ACTIVE_DEVICE"),
        (429, "RATE_LIMITED"),
    ],
)
def test_spotify_http_error_handling(tmp_path, status_code, expected_code):
    token_path = tmp_path / "tokens.json"
    token_path.write_text(json.dumps({"access_token": "tok_123", "expires_at": 9999999999.0}), encoding="utf-8")
    auth = SpotifyAuthManager(client_id="cid", token_path=token_path)
    client = SpotifyClient(auth)

    err = urllib.error.HTTPError(
        url="https://api.spotify.com/v1/me/player/pause",
        code=status_code,
        msg="error",
        hdrs={"Retry-After": "12"},
        fp=io.BytesIO(b'{"error": {"message": "denied"}}'),
    )
    with patch("urllib.request.urlopen", side_effect=err):
        res = client.pause()

    assert res.ok is False
    assert res.data["error_code"] == expected_code


@pytest.mark.unit
def test_spotify_unauthenticated_returns_clear_error(tmp_path):
    auth = SpotifyAuthManager(client_id="cid", token_path=tmp_path / "missing.json")
    client = SpotifyClient(auth)
    res = client.get_devices()
    assert res.ok is False
    assert res.data["error_code"] == "NOT_AUTHENTICATED"


# =========================================================================
# PHASE C, D & E: INTENT ROUTING, REGISTRY, SECURITY, VOICE-TO-ACTION
# =========================================================================


@pytest.mark.unit
@pytest.mark.parametrize(
    "command,expected_name,expected_tool",
    [
        ("can you take a screenshot", "capture_screenshot", "capture_screenshot"),
        ("tell me what's on my screen", "analyze_screen", "analyze_screen"),
        ("what's playing on spotify", "spotify_status", "spotify_status"),
        ("pause spotify", "spotify_playback", "spotify_playback"),
        ("spotify volume 65", "spotify_playback", "spotify_playback"),
        ("can you open notepad and check git status", "llm_planner", None),
        ("open", "clarify", None),
    ],
)
def test_intent_router_command_understanding(command, expected_name, expected_tool):
    router = IntentRouter()
    routed = router.route(command)
    assert routed.name == expected_name
    assert routed.tool == expected_tool


@pytest.mark.unit
def test_tool_registry_contains_screenshot_and_spotify_tools():
    reg = ToolRegistry()
    available = set(reg.list_tools())
    for name in ("capture_screenshot", "analyze_screen", "spotify_playback", "spotify_status"):
        assert name in available

    ok, cleaned, err = reg.validate_tool_call("spotify_playback", {"action": "volume", "volume_percent": 50})
    assert ok is True and err is None and cleaned["volume_percent"] == 50

    bad_ok, _, bad_err = reg.validate_tool_call("spotify_playback", {"action": "volume", "volume_percent": 999})
    assert bad_ok is False and bad_err is not None


@pytest.mark.security
def test_security_policy_enforces_mode_and_consent():
    policy = SecurityPolicyEngine()
    denied = policy.evaluate_tool("capture_screenshot", {}, actor="test", mode_allowed=False)
    assert denied.allowed is False

    decision = policy.evaluate_tool("flash_firmware", {"port": "COM3", "firmware_path": "a.bin"}, actor="test", mode_allowed=True)
    assert decision.allowed is True
    assert policy.authorize_with_consent(decision, "confirm?", lambda _p: False, actor="test", action_name="flash") is False


@pytest.mark.unit
def test_voice_wake_word_to_spotify_action_pipeline(tmp_path):
    """Voice transcript -> WakeWordParser -> IntentRouter -> GUIController.execute."""
    woke, cmd, _ = WakeWordParser().parse("Jarvis pause spotify")
    assert woke is True
    assert cmd == "pause spotify"

    routed = IntentRouter().route(cmd)
    assert routed.tool == "spotify_playback"
    assert routed.arguments == {"action": "pause"}

    gui = GUIController()
    gui.sandbox_mode = False
    with patch("core.integrations.spotify.SpotifyClient.pause", return_value=ActionResult(True, "Paused Spotify playback.")):
        res = gui.execute(routed.tool, routed.arguments)
    assert res.ok is True
    assert "Paused" in res.message
