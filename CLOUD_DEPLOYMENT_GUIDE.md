# J.A.R.V.I.S. 2.0 — Cloud Deployment Guide

## 1. Platform Comparison
| Platform | Pros | Limitations | Expected Monthly Cost |
| :--- | :--- | :--- | :--- |
| **Fly.io** | Persistent volumes for SQLite WAL, native WebSockets, `fly.toml` simplicity | Sleeps on free/hobby unless configured | ~$0–$5/mo (1 shared-cpu-1x + 1GB volume) |
| **Railway** | Fast Git/Docker deploy, persistent volumes, easy env vars | Trial credit expires; usage-based | ~$5/mo |
| **Render** | Simple Docker web service, managed TLS | Free tier spins down & lacks persistent disk | ~$7/mo (Starter + Disk) |
| **AWS / GCP / Azure** | Enterprise IAM, managed DBs, VPCs | Higher ops complexity & baseline cost | ~$12–$30+/mo |

**Recommended:** **Fly.io** or **Railway** with a persistent `/data` volume for SQLite WAL.

## 2. Local Container Verification
```bash
cp .env.cloud.example .env.cloud
# Fill JARVIS_OPENAI_API_KEY and JARVIS_CORS_ORIGINS in .env.cloud
docker compose up --build
```
Verify health: `curl http://127.0.0.1:8000/health`

## 3. Database Migrations, Backup & Rollback
- **Migrations:** `CloudDatabase._migrate()` applies idempotent schema migrations automatically on startup (`schema_migrations` table).
- **Backup:** Snapshot `/data/cloud_jarvis.sqlite3` using `sqlite3 /data/cloud_jarvis.sqlite3 ".backup /data/backup.sqlite3"` or volume snapshots.
- **Rollback:** Stop container, restore previous Docker image tag and `/data/backup.sqlite3`, and restart.
