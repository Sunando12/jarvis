"""
Spotify OAuth 2.0 PKCE authentication and Web API playback integration.

Respects Spotify account restrictions (e.g. Premium required for playback
control endpoints, active device requirement) and never stores or logs raw
client secrets or access tokens.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.contracts import ActionResult
from core.security.audit_log import redact_secrets


SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API_BASE = "https://api.spotify.com/v1"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
DEFAULT_SCOPES = (
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
)


class SpotifyAuthManager:
    """Manages OAuth 2.0 PKCE authentication and local token persistence for Spotify."""

    def __init__(
        self,
        client_id: Optional[str] = None,
        redirect_uri: Optional[str] = None,
        token_path: Optional[Path] = None,
        timeout_s: float = 10.0,
    ) -> None:
        self.client_id = (client_id if client_id is not None else os.getenv("JARVIS_SPOTIFY_CLIENT_ID", "")).strip()
        self.redirect_uri = (
            redirect_uri
            if redirect_uri is not None
            else os.getenv("JARVIS_SPOTIFY_REDIRECT_URI", DEFAULT_REDIRECT_URI)
        ).strip() or DEFAULT_REDIRECT_URI
        default_path = Path("data/spotify_tokens.json")
        self.token_path = Path(token_path) if token_path is not None else default_path
        self.timeout_s = timeout_s
        self._tokens: Dict[str, Any] = {}
        self._load_tokens()

    def is_configured(self) -> bool:
        return bool(self.client_id)

    def has_valid_token(self) -> bool:
        if not self._tokens:
            self._load_tokens()
        return bool(self._tokens.get("access_token") or self._tokens.get("refresh_token"))

    @staticmethod
    def generate_pkce_pair() -> Tuple[str, str]:
        """Return (code_verifier, code_challenge) using S256."""
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return verifier, challenge

    def build_auth_url(
        self,
        *,
        state: Optional[str] = None,
        scopes: Tuple[str, ...] = DEFAULT_SCOPES,
        confirm_cb: Optional[Callable[[str], bool]] = None,
    ) -> ActionResult:
        """Build an OAuth 2.0 PKCE authorization URL after explicit user consent."""
        if not self.is_configured():
            return ActionResult(
                False,
                "Spotify Web API is not configured. Set JARVIS_SPOTIFY_CLIENT_ID in .env.",
                data={"error_code": "NOT_CONFIGURED"},
            )
        if confirm_cb is not None:
            approved = confirm_cb(
                "Allow J.A.R.V.I.S. to connect to your Spotify account for playback control?"
            )
            if not approved:
                return ActionResult(
                    False,
                    "Spotify account authorization declined by user.",
                    data={"error_code": "USER_DECLINED"},
                )

        verifier, challenge = self.generate_pkce_pair()
        oauth_state = state or secrets.token_urlsafe(24)
        params = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "redirect_uri": self.redirect_uri,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
                "scope": " ".join(scopes),
                "state": oauth_state,
            }
        )
        return ActionResult(
            True,
            "Spotify authorization URL generated.",
            data={
                "auth_url": f"{SPOTIFY_AUTH_URL}?{params}",
                "code_verifier": verifier,
                "state": oauth_state,
            },
        )

    def _post_token(self, form_data: Dict[str, str]) -> ActionResult:
        encoded = urllib.parse.urlencode(form_data).encode("utf-8")
        req = urllib.request.Request(
            SPOTIFY_TOKEN_URL,
            data=encoded,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            return ActionResult(
                False,
                f"Spotify token request failed (HTTP {exc.code}): {redact_secrets(body)}",
                data={"status": exc.code, "error_code": "TOKEN_ERROR"},
            )
        except Exception as exc:
            return ActionResult(
                False,
                f"Spotify token request error: {redact_secrets(str(exc))}",
                data={"error_code": "TOKEN_NETWORK_ERROR"},
            )

        expires_in = int(payload.get("expires_in", 3600))
        tokens = {
            "access_token": payload.get("access_token", ""),
            "refresh_token": payload.get("refresh_token") or self._tokens.get("refresh_token", ""),
            "token_type": payload.get("token_type", "Bearer"),
            "scope": payload.get("scope", ""),
            "expires_at": time.time() + max(expires_in, 60),
        }
        self._tokens = tokens
        self._save_tokens()
        return ActionResult(True, "Spotify tokens updated.", data={"expires_at": tokens["expires_at"]})

    def exchange_code(self, code: str, code_verifier: str) -> ActionResult:
        """Exchange an authorization code + PKCE verifier for access and refresh tokens."""
        if not self.is_configured():
            return ActionResult(False, "Spotify client ID is not configured.")
        if not code or not code_verifier:
            return ActionResult(False, "Authorization code and code_verifier are required.")
        return self._post_token(
            {
                "grant_type": "authorization_code",
                "code": code.strip(),
                "redirect_uri": self.redirect_uri,
                "client_id": self.client_id,
                "code_verifier": code_verifier.strip(),
            }
        )

    def refresh_access_token(self) -> ActionResult:
        """Refresh the stored Spotify access token using the refresh token."""
        if not self.is_configured():
            return ActionResult(False, "Spotify client ID is not configured.")
        refresh_token = self._tokens.get("refresh_token")
        if not refresh_token:
            return ActionResult(
                False,
                "No Spotify refresh token available; re-authorization required.",
                data={"error_code": "NO_REFRESH_TOKEN"},
            )
        return self._post_token(
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": self.client_id,
            }
        )

    def get_access_token(self) -> Optional[str]:
        """Return a valid access token, refreshing it automatically if expired."""
        if not self._tokens:
            self._load_tokens()
        token = self._tokens.get("access_token")
        expires_at = float(self._tokens.get("expires_at") or 0.0)
        if token and time.time() < (expires_at - 30):
            return str(token)
        if self._tokens.get("refresh_token") and self.is_configured():
            res = self.refresh_access_token()
            if res.ok:
                return str(self._tokens.get("access_token") or "")
        return str(token) if token else None

    def revoke_local_tokens(self) -> ActionResult:
        self._tokens = {}
        try:
            if self.token_path.exists():
                self.token_path.unlink()
        except Exception as exc:
            return ActionResult(False, f"Could not delete token file: {exc}")
        return ActionResult(True, "Local Spotify tokens removed.")

    def _load_tokens(self) -> None:
        try:
            if self.token_path.exists():
                data = json.loads(self.token_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._tokens = data
        except Exception:
            self._tokens = {}

    def _save_tokens(self) -> None:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(json.dumps(self._tokens, indent=2), encoding="utf-8")


class SpotifyClient:
    """Spotify Web API client with device discovery, search, and playback controls."""

    def __init__(
        self,
        auth_manager: Optional[SpotifyAuthManager] = None,
        timeout_s: float = 10.0,
    ) -> None:
        self.auth_manager = auth_manager or SpotifyAuthManager()
        self.timeout_s = timeout_s

    def _api_request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        _retry_auth: bool = True,
    ) -> ActionResult:
        token = self.auth_manager.get_access_token()
        if not token:
            return ActionResult(
                False,
                "Spotify Web API is not authenticated.",
                data={"error_code": "NOT_AUTHENTICATED", "requires_auth": True},
            )

        url = f"{SPOTIFY_API_BASE}{path}"
        if params:
            filtered = {k: v for k, v in params.items() if v is not None}
            if filtered:
                url = f"{url}?{urllib.parse.urlencode(filtered)}"

        body_bytes = json.dumps(json_body).encode("utf-8") if json_body is not None else None
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        if body_bytes is not None:
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                parsed = json.loads(raw) if raw else {}
                return ActionResult(True, "OK", data=parsed if isinstance(parsed, dict) else {"items": parsed})
        except urllib.error.HTTPError as exc:
            raw_err = exc.read().decode("utf-8", errors="replace")
            if exc.code == 401 and _retry_auth:
                refreshed = self.auth_manager.refresh_access_token()
                if refreshed.ok:
                    return self._api_request(
                        method,
                        path,
                        params=params,
                        json_body=json_body,
                        _retry_auth=False,
                    )
                return ActionResult(
                    False,
                    "Spotify authentication expired; please re-authorize.",
                    data={"error_code": "UNAUTHORIZED", "status": 401},
                )
            if exc.code == 403:
                return ActionResult(
                    False,
                    "Spotify rejected playback control (HTTP 403). Spotify Premium and playback scopes are required.",
                    data={"error_code": "PREMIUM_REQUIRED", "status": 403, "detail": redact_secrets(raw_err)},
                )
            if exc.code == 404:
                return ActionResult(
                    False,
                    "No active Spotify playback device found. Open Spotify on a device first.",
                    data={"error_code": "NO_ACTIVE_DEVICE", "status": 404, "detail": redact_secrets(raw_err)},
                )
            if exc.code == 429:
                retry_after = exc.headers.get("Retry-After", "unknown") if exc.headers else "unknown"
                return ActionResult(
                    False,
                    f"Spotify API rate limit exceeded. Retry after {retry_after}s.",
                    data={"error_code": "RATE_LIMITED", "status": 429, "retry_after": retry_after},
                )
            return ActionResult(
                False,
                f"Spotify API error (HTTP {exc.code}): {redact_secrets(raw_err)}",
                data={"error_code": "API_ERROR", "status": exc.code},
            )
        except Exception as exc:
            return ActionResult(
                False,
                f"Spotify network error: {redact_secrets(str(exc))}",
                data={"error_code": "NETWORK_ERROR"},
            )

    def get_devices(self) -> ActionResult:
        res = self._api_request("GET", "/me/player/devices")
        if not res.ok:
            return res
        devices = list(res.data.get("devices") or [])
        return ActionResult(True, f"Found {len(devices)} Spotify device(s).", data={"devices": devices})

    def search(self, query: str, search_type: str = "track", limit: int = 5) -> ActionResult:
        clean_q = (query or "").strip()
        if not clean_q:
            return ActionResult(False, "Spotify search query cannot be empty.")
        valid_type = search_type if search_type in {"track", "album", "artist", "playlist"} else "track"
        res = self._api_request(
            "GET",
            "/search",
            params={"q": clean_q, "type": valid_type, "limit": max(1, min(int(limit), 20))},
        )
        if not res.ok:
            return res
        bucket_key = f"{valid_type}s"
        items = list((res.data.get(bucket_key) or {}).get("items") or [])
        return ActionResult(True, f"Found {len(items)} {valid_type} result(s).", data={"items": items, "type": valid_type})

    def _resolve_device_id(self, device_id: Optional[str]) -> Tuple[Optional[str], Optional[ActionResult]]:
        if device_id:
            return device_id, None
        dev_res = self.get_devices()
        if not dev_res.ok:
            return None, dev_res
        devices: List[Dict[str, Any]] = list(dev_res.data.get("devices") or [])
        if not devices:
            return None, ActionResult(
                False,
                "No Spotify playback devices found. Open Spotify on your desktop or phone first.",
                data={"error_code": "NO_ACTIVE_DEVICE"},
            )
        active = next((d for d in devices if d.get("is_active")), None)
        chosen = active or devices[0]
        return str(chosen.get("id") or ""), None

    def play(
        self,
        *,
        query: Optional[str] = None,
        uri: Optional[str] = None,
        search_type: str = "track",
        device_id: Optional[str] = None,
    ) -> ActionResult:
        target_uri = (uri or "").strip() or None
        track_label = query or target_uri or "current playback"
        if query and not target_uri:
            search_res = self.search(query, search_type=search_type, limit=1)
            if not search_res.ok:
                return search_res
            items = search_res.data.get("items") or []
            if not items:
                return ActionResult(
                    False,
                    f"No Spotify {search_type} found matching '{query}'.",
                    data={"error_code": "NOT_FOUND"},
                )
            first = items[0]
            target_uri = first.get("uri")
            name = first.get("name", query)
            artists = ", ".join(a.get("name", "") for a in (first.get("artists") or []) if a.get("name"))
            track_label = f"{name} by {artists}" if artists else name

        resolved_device, err = self._resolve_device_id(device_id)
        if err is not None:
            return err

        body: Optional[Dict[str, Any]] = None
        if target_uri:
            if ":track:" in target_uri:
                body = {"uris": [target_uri]}
            else:
                body = {"context_uri": target_uri}

        res = self._api_request(
            "PUT",
            "/me/player/play",
            params={"device_id": resolved_device} if resolved_device else None,
            json_body=body,
        )
        if not res.ok:
            return res
        return ActionResult(
            True,
            f"Playing {track_label} on Spotify.",
            data={"uri": target_uri, "device_id": resolved_device, "track": track_label},
        )

    def pause(self, device_id: Optional[str] = None) -> ActionResult:
        res = self._api_request(
            "PUT",
            "/me/player/pause",
            params={"device_id": device_id} if device_id else None,
        )
        return ActionResult(True, "Paused Spotify playback.") if res.ok else res

    def resume(self, device_id: Optional[str] = None) -> ActionResult:
        res = self._api_request(
            "PUT",
            "/me/player/play",
            params={"device_id": device_id} if device_id else None,
        )
        return ActionResult(True, "Resumed Spotify playback.") if res.ok else res

    def next_track(self, device_id: Optional[str] = None) -> ActionResult:
        res = self._api_request(
            "POST",
            "/me/player/next",
            params={"device_id": device_id} if device_id else None,
        )
        return ActionResult(True, "Skipped to next Spotify track.") if res.ok else res

    def previous_track(self, device_id: Optional[str] = None) -> ActionResult:
        res = self._api_request(
            "POST",
            "/me/player/previous",
            params={"device_id": device_id} if device_id else None,
        )
        return ActionResult(True, "Returned to previous Spotify track.") if res.ok else res

    def set_volume(self, volume_percent: int, device_id: Optional[str] = None) -> ActionResult:
        clamped = max(0, min(100, int(volume_percent)))
        params: Dict[str, Any] = {"volume_percent": clamped}
        if device_id:
            params["device_id"] = device_id
        res = self._api_request("PUT", "/me/player/volume", params=params)
        return ActionResult(True, f"Set Spotify volume to {clamped}%.", data={"volume_percent": clamped}) if res.ok else res

    def get_playback_state(self) -> ActionResult:
        res = self._api_request("GET", "/me/player")
        if not res.ok:
            return res
        if not res.data:
            return ActionResult(True, "No active Spotify playback right now.", data={"is_playing": False})
        item = res.data.get("item") or {}
        device = res.data.get("device") or {}
        artists = ", ".join(a.get("name", "") for a in (item.get("artists") or []) if a.get("name"))
        title = item.get("name", "Unknown")
        state = "Playing" if res.data.get("is_playing") else "Paused"
        summary = f"{state}: {title}" + (f" by {artists}" if artists else "")
        if device.get("name"):
            summary += f" on {device['name']}"
        return ActionResult(
            True,
            summary,
            data={
                "is_playing": bool(res.data.get("is_playing")),
                "track": title,
                "artists": artists,
                "device": device.get("name"),
                "volume_percent": device.get("volume_percent"),
            },
        )
