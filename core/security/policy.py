"""Least-privilege security policy engine for tool, file, network, and subprocess access."""
from __future__ import annotations

import ipaddress
import os
import socket
import urllib.parse
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Optional, Set, Tuple

from core.security.audit_log import SecurityAuditLog


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    requires_confirmation: bool
    risk_level: RiskLevel
    reason: str


class SecurityPolicyEngine:
    """Enforces least-privilege execution, path/network boundaries, and consent gates."""

    HIGH_IMPACT_TOOLS: Set[str] = {
        "close_window",
        "delete_focused_item",
        "submit_focused_form",
        "run_script",
        "open_command_prompt",
        "flash_firmware",
        "type_in_focused_app",
        "press_shortcut",
    }

    CRITICAL_TOOLS: Set[str] = {
        "flash_firmware",
        "delete_focused_item",
        "run_script",
    }

    _SENSITIVE_PATH_FRAGMENTS: Tuple[str, ...] = (
        "\\.ssh\\",
        "\\.aws\\",
        "\\.gnupg\\",
        "\\appdata\\local\\google\\chrome\\user data",
        "\\system32\\config",
    )

    def __init__(
        self,
        sandbox_mode: bool = True,
        audit_log: Optional[SecurityAuditLog] = None,
        workspace_root: Optional[Path] = None,
    ) -> None:
        self.sandbox_mode = bool(sandbox_mode)
        self.audit_log = audit_log or SecurityAuditLog()
        self.workspace_root = (workspace_root or Path.cwd()).resolve()

    def classify_tool_risk(self, tool_name: str) -> RiskLevel:
        if tool_name in self.CRITICAL_TOOLS:
            return RiskLevel.CRITICAL
        if tool_name in self.HIGH_IMPACT_TOOLS:
            return RiskLevel.HIGH
        if tool_name in {"click_ui_element", "set_clipboard_text", "open_file_or_folder", "open_application"}:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW

    def evaluate_tool(
        self,
        tool_name: str,
        arguments: dict,
        *,
        actor: str = "agent",
        mode_allowed: bool = True,
        correlation_id: Optional[str] = None,
    ) -> PolicyDecision:
        """Evaluate whether a tool call is permitted, requires confirmation, or is blocked."""
        risk = self.classify_tool_risk(tool_name)

        if self.sandbox_mode and not mode_allowed:
            self.audit_log.record(
                action=f"tool:{tool_name}",
                decision="deny",
                risk_level=risk.value,
                actor=actor,
                reason="Blocked by active mode tool allowlist",
                correlation_id=correlation_id,
                metadata={"arguments": arguments},
            )
            return PolicyDecision(False, False, risk, f"Tool '{tool_name}' is restricted in the active mode.")

        # Validate path arguments if present
        for key in ("path", "script_path", "firmware_path", "repo_path"):
            val = arguments.get(key)
            if isinstance(val, str) and val.strip():
                ok_path, path_reason = self.check_file_access(val, write=(tool_name in {"flash_firmware", "run_script"}))
                if not ok_path:
                    self.audit_log.record(
                        action=f"tool:{tool_name}",
                        decision="deny",
                        risk_level=RiskLevel.HIGH.value,
                        actor=actor,
                        target=val,
                        reason=path_reason,
                        correlation_id=correlation_id,
                    )
                    return PolicyDecision(False, False, RiskLevel.HIGH, path_reason)

        needs_confirm = self.sandbox_mode and (risk in {RiskLevel.HIGH, RiskLevel.CRITICAL})
        if tool_name == "run_script" and arguments.get("dry_run") is True:
            needs_confirm = False

        decision_label = "confirm_required" if needs_confirm else "allow"
        self.audit_log.record(
            action=f"tool:{tool_name}",
            decision=decision_label,
            risk_level=risk.value,
            actor=actor,
            reason="Policy evaluation passed",
            correlation_id=correlation_id,
            metadata={"arguments": arguments},
        )
        return PolicyDecision(True, needs_confirm, risk, "Allowed")

    def can_toggle_sandbox(self, target_state: bool, source: str = "ui") -> Tuple[bool, str]:
        """Prevent unattended voice commands from disabling sandbox protections."""
        if not target_state and source.lower() == "voice":
            self.audit_log.record(
                action="sandbox:disable",
                decision="deny",
                risk_level=RiskLevel.CRITICAL.value,
                actor="voice",
                reason="Voice-triggered sandbox disable is prohibited; use HUD toggle or explicit UI confirmation.",
            )
            return False, "Disabling Sandbox mode via voice is blocked for security. Use the HUD button."
        self.audit_log.record(
            action=f"sandbox:{'enable' if target_state else 'disable'}",
            decision="allow",
            risk_level=RiskLevel.HIGH.value if not target_state else RiskLevel.LOW.value,
            actor=source,
            reason="Sandbox state change permitted",
        )
        return True, "Permitted"

    def check_file_access(self, raw_path: str, write: bool = False) -> Tuple[bool, str]:
        """Enforce path safety boundaries against sensitive credential/system stores."""
        try:
            expanded = os.path.expandvars(os.path.expanduser(raw_path.strip().strip('"').strip("'")))
            resolved = Path(expanded).resolve()
        except Exception as exc:
            return False, f"Invalid path '{raw_path}': {exc}"

        lowered = str(resolved).lower().replace("/", "\\")
        if self.sandbox_mode:
            for frag in self._SENSITIVE_PATH_FRAGMENTS:
                if frag in lowered:
                    return False, f"Access to sensitive path '{resolved}' is blocked in Sandbox mode."
            if lowered.endswith("\\.env") or lowered.endswith("\\.env.local"):
                return False, f"Access to environment secret file '{resolved.name}' is blocked in Sandbox mode."
            if write:
                sys_root = os.environ.get("SystemRoot", r"C:\Windows").lower()
                if lowered.startswith(sys_root):
                    return False, f"Write/execution inside system directory '{resolved}' is blocked in Sandbox mode."
        return True, "Path allowed"

    def check_url(self, url: str, resolve_dns: bool = True) -> Tuple[bool, str]:
        """Validate URL scheme and block SSRF to loopback/private/link-local addresses."""
        parsed = urllib.parse.urlparse(url.strip())
        scheme = parsed.scheme.lower()
        if self.sandbox_mode and scheme != "https":
            return False, f"Sandbox violation: Only HTTPS is permitted (got '{scheme}')."
        if scheme not in {"http", "https"}:
            return False, f"Unsupported URL scheme '{scheme}'."

        hostname = (parsed.hostname or "").strip().lower()
        if not hostname:
            return False, "Missing hostname in URL."

        if self.sandbox_mode:
            if hostname in {"localhost", "localhost.localdomain"}:
                return False, f"Sandbox violation: Access to '{hostname}' is blocked."
            # Direct IP literal check
            try:
                ip_obj = ipaddress.ip_address(hostname)
                if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
                    return False, f"Sandbox violation: Restricted IP '{hostname}'."
            except ValueError:
                if resolve_dns:
                    try:
                        infos = socket.getaddrinfo(hostname, None)
                        for info in infos:
                            ip_str = info[4][0].split("%")[0]
                            ip_obj = ipaddress.ip_address(ip_str)
                            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
                                return False, f"Sandbox violation: Host '{hostname}' resolved to restricted IP '{ip_str}'."
                    except socket.gaierror:
                        # Allow DNS failure to be handled by caller's network error path
                        pass
        return True, "URL allowed"

    def authorize_with_consent(
        self,
        decision: PolicyDecision,
        prompt: str,
        confirm_cb: Callable[[str], bool],
        *,
        actor: str = "agent",
        action_name: str = "",
        correlation_id: Optional[str] = None,
    ) -> bool:
        """Run interactive confirmation when required and audit the user's decision."""
        if not decision.allowed:
            return False
        if not decision.requires_confirmation:
            return True
        approved = bool(confirm_cb(prompt))
        self.audit_log.record(
            action=action_name or "consent",
            decision="confirm_approved" if approved else "confirm_declined",
            risk_level=decision.risk_level.value,
            actor=actor,
            reason=prompt,
            correlation_id=correlation_id,
        )
        return approved
