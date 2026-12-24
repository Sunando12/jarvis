# J.A.R.V.I.S. 2.0 — Cloud & Mobile API Reference

The FastAPI backend (`cloud/app.py`) exposes REST (`/api/v1/*`), WebSocket (`/ws/chat`, `/ws/device/{device_id}`), and the responsive web UI (`/`).

> **Deployment Note:** Public cloud hosting is not pre-provisioned in this repository. Follow [CLOUD_DEPLOYMENT_GUIDE.md](../CLOUD_DEPLOYMENT_GUIDE.md) to deploy with a persistent `/data` volume; mobile access when your laptop is off requires the cloud backend to be hosted and running.

## Endpoints

### Health & UI
- `GET /` — Responsive mobile/desktop web interface (`cloud/static/index.html`).
- `GET /health` & `GET /api/v1/health` — Returns status, hybrid mode, cloud/local adapter availability, and session cost.

### Authentication (`Bearer` Token)
- `POST /api/v1/auth/register` — `{ "username", "password" }` (min 3 / 8 chars). Passwords hashed with `scrypt`.
- `POST /api/v1/auth/login` — `{ "username", "password", "device_name" }` → returns `access_token`.
- `POST /api/v1/auth/logout` — Revokes current session token.
- `GET /api/v1/auth/me` — Returns current user profile.

### Chat, Models & WebSockets
- `POST /api/v1/chat` — `{ "message", "conversation_id?", "complexity?", "privacy_sensitive?" }`.
- `WS /ws/chat?token=<access_token>` — Send `{"type": "chat", "message": "..."}` or `{"type": "stop"}`; receives `token`, `done`, `stopped`, or `error` frames.
- `GET /api/v1/conversations` / `GET /api/v1/conversations/{id}/messages` / `DELETE /api/v1/conversations/{id}`.
- `GET /api/v1/models` & `POST /api/v1/hybrid/mode`.

### Memory, Data Ownership & Usage
- `POST /api/v1/memory/sync` — Requires `"consent": true` (returns `403` otherwise).
- `GET /api/v1/memory` / `DELETE /api/v1/memory/{id}`.
- `GET /api/v1/account/export` & `DELETE /api/v1/account/data`.
- `GET /api/v1/usage` — Token, cost, and `budget_warning` (`>= 80%` of limit).

### Local-Cloud Device Bridge
- `POST /api/v1/devices/register` — Returns `device_id` and `device_token`.
- `GET /api/v1/devices` — Lists user devices and `online`/`offline` status.
- `POST /api/v1/devices/{device_id}/dispatch` — Dispatches task to online device (`503` if offline).
- `WS /ws/device/{device_id}` — Authenticated outbound WebSocket from `cloud/device_bridge_client.py`.
