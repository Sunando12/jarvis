"""Cloud authentication, scrypt password hashing, token validation, and rate limiting."""
from __future__ import annotations

import collections
import hashlib
import hmac
import secrets
import threading
import time
from typing import Deque, Dict, Optional, Tuple

from cloud.db import CloudDatabase


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    """Hash password using scrypt with a 16-byte random salt."""
    raw_salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=raw_salt, n=16384, r=8, p=1, dklen=32)
    return f"{raw_salt.hex()}:{dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of scrypt password hash."""
    try:
        salt_hex, dk_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def hash_token(token: str) -> str:
    """SHA-256 hash of bearer/device tokens so raw secrets are never persisted."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter per key."""

    def __init__(self, max_requests: int = 30, window_seconds: float = 60.0) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1.0, window_seconds)
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> Tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._hits.setdefault(key, collections.deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                return False, 0
            dq.append(now)
            return True, self.max_requests - len(dq)


class CloudAuthService:
    """Manages user registration, login, session issuance, and logout."""

    def __init__(self, db: CloudDatabase, session_ttl_s: float = 86400.0) -> None:
        self.db = db
        self.session_ttl_s = session_ttl_s

    def register(self, username: str, password: str) -> Tuple[bool, str]:
        clean_user = username.strip().lower()
        if len(clean_user) < 3 or len(password) < 8:
            return False, "Username must be >= 3 chars and password >= 8 chars."
        if self.db.get_user_by_username(clean_user) is not None:
            return False, "Username already exists."
        pw_hash = hash_password(password)
        uid = self.db.create_user(clean_user, pw_hash)
        return True, uid

    def login(self, username: str, password: str, device_name: str = "web") -> Optional[Tuple[str, str]]:
        user = self.db.get_user_by_username(username)
        if not user or not verify_password(password, user["password_hash"]):
            return None
        raw_token = secrets.token_urlsafe(32)
        self.db.create_session(hash_token(raw_token), user["id"], device_name[:64], self.session_ttl_s)
        return raw_token, user["id"]

    def validate_bearer(self, auth_header: Optional[str]) -> Optional[Dict[str, str]]:
        if not auth_header or not auth_header.lower().startswith("bearer "):
            return None
        raw_token = auth_header.split(" ", 1)[1].strip()
        if not raw_token:
            return None
        sess = self.db.get_session(hash_token(raw_token))
        if not sess:
            return None
        return {"user_id": str(sess["user_id"]), "username": str(sess["username"]), "device_name": str(sess["device_name"])}

    def logout(self, auth_header: Optional[str]) -> bool:
        if not auth_header or not auth_header.lower().startswith("bearer "):
            return False
        raw_token = auth_header.split(" ", 1)[1].strip()
        return self.db.revoke_session(hash_token(raw_token))
