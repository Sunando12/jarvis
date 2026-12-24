"""Sandboxed subprocess execution helper (strictly shell=False, bounded output & timeout)."""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Sequence

from core.security.audit_log import SecurityAuditLog

_SAFE_ENV_KEYS = (
    "PATH",
    "SYSTEMROOT",
    "COMSPEC",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "PROGRAMDATA",
    "HOME",
    "LANG",
)


@dataclass(frozen=True)
class SubprocessResult:
    ok: bool
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


class SandboxedSubprocessRunner:
    """Executes child processes safely without shell=True, with timeouts and sanitized env."""

    def __init__(
        self,
        audit_log: Optional[SecurityAuditLog] = None,
        default_timeout_s: float = 15.0,
        max_output_chars: int = 200_000,
    ) -> None:
        self.audit_log = audit_log or SecurityAuditLog()
        self.default_timeout_s = default_timeout_s
        self.max_output_chars = max_output_chars

    @staticmethod
    def build_sanitized_env(extra_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
        if extra_env:
            env.update(extra_env)
        return env

    def run(
        self,
        args: Sequence[str],
        *,
        cwd: Optional[Path | str] = None,
        timeout_s: Optional[float] = None,
        extra_env: Optional[Dict[str, str]] = None,
        actor: str = "system",
        hide_window: bool = True,
    ) -> SubprocessResult:
        if not args or not args[0].strip():
            return SubprocessResult(False, -1, "", "Empty command.")

        cmd = [str(a) for a in args]
        timeout = timeout_s if timeout_s is not None else self.default_timeout_s
        env = self.build_sanitized_env(extra_env)

        flags = 0
        startupinfo = None
        if hide_window and sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
            startupinfo.wShowWindow = 0

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(cwd) if cwd else None,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
                creationflags=flags,
                startupinfo=startupinfo,
                check=False,
            )
            stdout = (proc.stdout or "")[: self.max_output_chars]
            stderr = (proc.stderr or "")[: self.max_output_chars]
            self.audit_log.record(
                action="subprocess:run",
                decision="allow",
                risk_level="medium",
                actor=actor,
                target=cmd[0],
                reason=f"exit={proc.returncode}",
                metadata={"args": cmd[1:8]},
            )
            return SubprocessResult(proc.returncode == 0, proc.returncode, stdout, stderr, timed_out=False)
        except subprocess.TimeoutExpired as exc:
            self.audit_log.record(
                action="subprocess:run",
                decision="timeout",
                risk_level="medium",
                actor=actor,
                target=cmd[0],
                reason=f"Timed out after {timeout}s",
            )
            return SubprocessResult(
                False,
                -1,
                str(exc.stdout or "")[: self.max_output_chars],
                f"Process timed out after {timeout}s",
                timed_out=True,
            )
        except Exception as exc:
            self.audit_log.record(
                action="subprocess:run",
                decision="error",
                risk_level="medium",
                actor=actor,
                target=cmd[0],
                reason=str(exc),
            )
            return SubprocessResult(False, -1, "", str(exc), timed_out=False)
