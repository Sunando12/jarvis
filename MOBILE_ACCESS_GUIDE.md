# J.A.R.V.I.S. 2.0 — Mobile & Multi-Device Access Guide

1. **Open the Web Interface:** Navigate to your cloud URL (e.g., `https://your-jarvis-domain.example` or `http://127.0.0.1:8000` locally) on Desktop, Android Chrome, or iPhone Safari.
2. **Sign In:** Register an account (username >= 3 chars, password >= 8 chars) and log in.
3. **Chat & Streaming:** Type or tap **Mic** (uses browser `SpeechRecognition` when supported) and tap **Send**; tap **Stop** to cancel streaming immediately.
4. **Hybrid Mode & Status:** Use the header dropdown to switch between `Local First`, `Cloud First`, `Automatic Hybrid`, `Offline Only`, and `Manual`. Check the **Laptop** pill (`Online` / `Offline`) and **Model** badge (`[LOCAL]` / `[CLOUD]`).
5. **Connecting Your Windows Laptop:**
   - Register a device via `POST /api/v1/devices/register` to obtain `device_id` and `device_token`.
   - Run `LocalDeviceBridgeClient` on your laptop pointing to `wss://<your-cloud-host>` — your laptop connects outbound safely without opening any firewall ports.
