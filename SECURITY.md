# J.A.R.V.I.S. 2.0 — Security Architecture

## 1. Threat Model & Trust Boundaries
- **Default Posture:** Least-privilege (`sandbox_mode=True` by default).
- **Untrusted Inputs:** External MCP servers, web pages fetched via Playwright, and LLM-generated tool arguments are treated as untrusted.
- **Voice Channel Restriction:** Voice commands cannot disable Sandbox mode (`SecurityPolicyEngine.can_toggle_sandbox(..., source="voice")` denies the request and logs a `CRITICAL` audit event).

## 2. Controls Implemented (`core/security/`)
| Control | Implementation |
| :--- | :--- |
| **Least-Privilege Tool Gate** | `SecurityPolicyEngine.evaluate_tool()` classifies tools into `LOW`, `MEDIUM`, `HIGH`, and `CRITICAL` risk levels and enforces mode allowlists. |
| **Explicit Consent** | High/critical actions (`close_window`, `delete_focused_item`, `submit_focused_form`, `run_script`, `open_command_prompt`, `flash_firmware`, `type_in_focused_app`, `press_shortcut`) require interactive confirmation when Sandbox is ON. |
| **Sandboxed Subprocess Execution** | `SandboxedSubprocessRunner` enforces `shell=False`, sanitized environment variables, `CREATE_NO_WINDOW` on Windows, timeouts, and output caps. |
| **Path Boundaries** | `check_file_access()` blocks access to `.ssh`, `.aws`, `.gnupg`, `.env` files, browser credential stores, and `System32` writes in Sandbox mode. |
| **SSRF Protection** | `check_url()` enforces HTTPS in Sandbox mode and resolves DNS to block loopback, private (`RFC 1918`), and link-local (`169.254.0.0/16`) IPs. |
| **Audit Logging & Redaction** | `SecurityAuditLog` writes rotated JSONL events to `logs/security_audit.jsonl` with automatic redaction of keys matching `token`, `secret`, `password`, `api_key`, and `auth`. |
| **Vision Privacy** | `ScreenAnalyzer.is_capture_allowed()` blocks screen capture when sensitive window titles (password managers, private browsing, banking) are active. |
| **Untrusted MCP Policy** | `MCPServerPolicy` defaults to `trusted=False`, enforces per-request timeouts, and supports `allowed_tools` / `blocked_tools` filtering. |
