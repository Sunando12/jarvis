# J.A.R.V.I.S. 2.0 — Cloud & Hybrid Security Architecture

1. **Authentication & Sessions (`cloud/security.py`):**
   - Passwords hashed with `hashlib.scrypt` + 16-byte random salt; verified via `hmac.compare_digest`.
   - Bearer session tokens and device tokens are generated with `secrets.token_urlsafe(32)` and stored **only as SHA-256 hashes**.
   - Logout immediately revokes the session token (`revoked=1`).
2. **Rate Limiting & CORS:**
   - Separate sliding-window rate limits for `/api/v1/auth/*` and `/api/v1/*`.
   - Strict `JARVIS_CORS_ORIGINS` allowlist (no wildcard `*` with credentials).
3. **Data Isolation & Consent:**
   - All SQLite queries scope by authenticated `user_id`.
   - `POST /api/v1/memory/sync` rejects requests with `403 Forbidden` unless `consent=true`.
   - Users can export (`GET /api/v1/account/export`) or delete (`DELETE /api/v1/account/data`) all cloud data at any time.
4. **Local Device Protection:**
   - Outbound-only WebSocket from Windows laptop (`LocalDeviceBridgeClient`); local `SecurityPolicyEngine` + `confirm_cb` gate every remote task.
5. **Cost & Model Safety:**
   - Free models (`:free`) never silently fall back to paid models (`allow_paid_fallback=False`).
