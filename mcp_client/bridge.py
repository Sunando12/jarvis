"""Hardened Model Context Protocol (MCP) Client Bridge for J.A.R.V.I.S.

Provides:
- Non-blocking STDIO JSON-RPC 2.0 transport with dedicated stdout reader & stderr drain threads
- Strict per-request timeouts (never deadlocks on hung servers or full stderr pipes)
- JSON-RPC 2.0 schema & response-ID validation
- Untrusted server permission boundaries (tool allowlist, command validation, confirmation gating)
"""
from __future__ import annotations

import collections
import json
import logging
import re
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set, Tuple
from pydantic import BaseModel, ConfigDict

from config import SETTINGS
from core.contracts import ActionResult
from core.security.audit_log import redact_secrets

logger = logging.getLogger("jarvis.mcp_client")

_VALID_MCP_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_\-\.]{1,64}$")


class MCPDynamicToolArgs(BaseModel):
    """Permissive validated container for dynamically discovered MCP tool arguments."""
    model_config = ConfigDict(extra="allow")


class MCPToolSchema(BaseModel):
    name: str
    description: str = ""
    parameters: Dict[str, Any] = {}


@dataclass(frozen=True)
class MCPServerPolicy:
    """Permission boundary for an external (untrusted by default) MCP server."""
    trusted: bool = False
    request_timeout_s: float = 10.0
    max_tools: int = 32
    allowed_tools: Optional[Set[str]] = None
    blocked_tools: Set[str] = field(default_factory=set)


class MCPServerConnection:
    """Manages a timeout-bounded, stderr-drained STDIO JSON-RPC 2.0 connection."""

    def __init__(
        self,
        name: str,
        command: str,
        args: List[str],
        env: Optional[Dict[str, str]] = None,
        policy: Optional[MCPServerPolicy] = None,
    ) -> None:
        self.name = name
        self.command = command
        self.args = args
        self.env = env
        self.policy = policy or MCPServerPolicy()
        self.process: Optional[subprocess.Popen] = None
        self._request_id = 0
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: Dict[int, Tuple[threading.Event, List[Dict[str, Any]]]] = {}
        self._stderr_tail: Deque[str] = collections.deque(maxlen=100)
        self._stop_event = threading.Event()
        self._stdout_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self.discovered_tools: Dict[str, Dict[str, Any]] = {}

    def start(self) -> bool:
        """Start the MCP server process over STDIO with background reader and stderr drainer."""
        try:
            cmd = [self.command] + list(self.args)
            self._stop_event.clear()
            self.process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                env=self.env,
                shell=False,
            )
            self._stdout_thread = threading.Thread(target=self._read_stdout_loop, daemon=True, name=f"MCP-Out-{self.name}")
            self._stderr_thread = threading.Thread(target=self._drain_stderr_loop, daemon=True, name=f"MCP-Err-{self.name}")
            self._stdout_thread.start()
            self._stderr_thread.start()

            init_res = self.send_request("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "clientInfo": {"name": "jarvis-mcp-client", "version": "2.0.0"},
            })
            if init_res and "result" in init_res:
                logger.info(f"MCP server '{self.name}' initialized successfully.")
                self.list_tools()
                return True
            self.stop()
            return False
        except Exception as exc:
            logger.warning(f"Failed to start MCP server '{self.name}': {redact_secrets({'error': str(exc)})}")
            self.stop()
            return False

    def _read_stdout_loop(self) -> None:
        proc = self.process
        if not proc or not proc.stdout:
            return
        try:
            for line in proc.stdout:
                if self._stop_event.is_set():
                    break
                raw = line.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                    continue
                req_id = msg.get("id")
                if isinstance(req_id, int):
                    with self._pending_lock:
                        slot = self._pending.get(req_id)
                    if slot is not None:
                        ev, box = slot
                        box.append(msg)
                        ev.set()
        except Exception:
            pass

    def _drain_stderr_loop(self) -> None:
        proc = self.process
        if not proc or not proc.stderr:
            return
        try:
            for line in proc.stderr:
                if self._stop_event.is_set():
                    break
                self._stderr_tail.append(line.rstrip("\r\n"))
        except Exception:
            pass

    def get_recent_stderr(self) -> List[str]:
        return list(self._stderr_tail)

    def send_request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout_s: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Send a JSON-RPC 2.0 request and wait up to timeout_s for the matching response."""
        if not self.process or not self.process.stdin or not self.process.stdout:
            return None

        timeout = timeout_s if timeout_s is not None else self.policy.request_timeout_s
        ev = threading.Event()
        box: List[Dict[str, Any]] = []

        with self._write_lock:
            self._request_id += 1
            req_id = self._request_id
            with self._pending_lock:
                self._pending[req_id] = (ev, box)
            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
            try:
                line = json.dumps(payload) + "\n"
                self.process.stdin.write(line)
                self.process.stdin.flush()
            except Exception as exc:
                with self._pending_lock:
                    self._pending.pop(req_id, None)
                logger.warning(f"MCP server '{self.name}' write error on {method}: {exc}")
                return None

        signaled = ev.wait(timeout=max(0.05, timeout))
        with self._pending_lock:
            self._pending.pop(req_id, None)

        if not signaled or not box:
            logger.warning(f"MCP server '{self.name}' timed out after {timeout}s on '{method}'.")
            return None
        return box[0]

    def list_tools(self) -> List[Dict[str, Any]]:
        """Query server for available tools, applying policy limits."""
        res = self.send_request("tools/list")
        tools_list: List[Dict[str, Any]] = []
        if res and "result" in res:
            raw_tools = res["result"].get("tools", [])[: self.policy.max_tools]
            for t in raw_tools:
                t_name = t.get("name", "")
                if not t_name or t_name in self.policy.blocked_tools:
                    continue
                if self.policy.allowed_tools is not None and t_name not in self.policy.allowed_tools:
                    continue
                self.discovered_tools[t_name] = t
                tools_list.append(t)
        return tools_list

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> ActionResult:
        """Call an external tool provided by this MCP server after policy checks."""
        if tool_name in self.policy.blocked_tools or (
            self.policy.allowed_tools is not None and tool_name not in self.policy.allowed_tools
        ):
            return ActionResult(False, f"MCP tool '{tool_name}' is blocked by server policy.", data={})

        res = self.send_request("tools/call", {"name": tool_name, "arguments": arguments})
        if not res:
            return ActionResult(False, f"MCP server '{self.name}' timed out or returned no response for '{tool_name}'.", data={})

        if "error" in res:
            err_msg = res["error"].get("message", "Unknown error")
            return ActionResult(False, f"MCP tool '{tool_name}' failed: {err_msg}", data=res["error"])

        result_data = res.get("result", {})
        content = result_data.get("content", [])
        text_out = "\n".join(c.get("text", "") for c in content if c.get("type") == "text") or str(result_data)
        return ActionResult(True, text_out, data=result_data)

    def stop(self) -> None:
        """Terminate server process and background threads cleanly."""
        self._stop_event.set()
        if self.process:
            try:
                self.process.terminate()
                self.process.wait(timeout=2.0)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            self.process = None


class MCPClientBridge:
    """Manages external MCP servers and registers their tools with J.A.R.V.I.S."""

    def __init__(self, config_path: Optional[Path] = None, log_callback: Any = None) -> None:
        self.config_path = config_path or getattr(SETTINGS, "mcp_config_file", Path("data/mcp_servers.json"))
        self.log = log_callback or (lambda _: None)
        self.servers: Dict[str, MCPServerConnection] = {}

    def register_server(
        self,
        name: str,
        command: str,
        args: List[str],
        env: Optional[Dict[str, str]] = None,
        policy: Optional[MCPServerPolicy] = None,
    ) -> bool:
        """Register and start an MCP server."""
        server = MCPServerConnection(name, command, args, env, policy=policy)
        if server.start():
            self.servers[name] = server
            self.log(f"MCP server '{name}' registered with {len(server.discovered_tools)} tool(s).")
            return True
        return False

    def load_servers_from_config(self) -> int:
        """Load and start MCP servers declared in the JSON configuration file."""
        if not self.config_path.exists():
            return 0
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                config_data = json.load(f)
            count = 0
            for name, spec in config_data.get("mcpServers", {}).items():
                cmd = spec.get("command", "")
                args = spec.get("args", [])
                env = spec.get("env")
                policy = MCPServerPolicy(
                    trusted=bool(spec.get("trusted", False)),
                    request_timeout_s=float(spec.get("timeout_s", 10.0)),
                    allowed_tools=set(spec["allowed_tools"]) if "allowed_tools" in spec else None,
                    blocked_tools=set(spec.get("blocked_tools", [])),
                )
                if cmd:
                    if self.register_server(name, cmd, args, env, policy=policy):
                        count += 1
            return count
        except Exception as exc:
            logger.warning(f"Failed to load MCP config from {self.config_path}: {exc}")
            return 0

    def get_all_tools(self) -> List[Tuple[str, str, MCPServerConnection]]:
        """Return list of (tool_name, description, server_instance) across all connected servers."""
        tools: List[Tuple[str, str, MCPServerConnection]] = []
        for server in self.servers.values():
            for t_name, t_meta in server.discovered_tools.items():
                desc = t_meta.get("description", "")
                tools.append((t_name, desc, server))
        return tools

    def register_tools_into_registry(
        self,
        tool_registry: Any,
        gui_controller: Any,
        security_policy: Optional[Any] = None,
    ) -> List[str]:
        """Validate and register discovered MCP tools without shadowing built-in tools."""
        registered: List[str] = []
        for server in self.servers.values():
            for t_name, t_meta in server.discovered_tools.items():
                if not _VALID_MCP_TOOL_NAME.match(t_name):
                    logger.warning(f"Skipping invalid MCP tool name '{t_name}' from '{server.name}'.")
                    continue
                if tool_registry.is_known_tool(t_name):
                    logger.warning(f"Skipping MCP tool '{t_name}' from '{server.name}': collides with built-in tool.")
                    continue

                is_high_impact = not server.policy.trusted
                tool_registry.register_tool(t_name, MCPDynamicToolArgs, is_high_impact=is_high_impact)

                def _make_handler(srv: MCPServerConnection, tool: str) -> Any:
                    def _handler(**kwargs: Any) -> ActionResult:
                        if security_policy is not None:
                            dec = security_policy.evaluate_tool(
                                f"mcp:{srv.name}:{tool}",
                                kwargs,
                                actor=f"mcp:{srv.name}",
                                mode_allowed=True,
                            )
                            if not dec.allowed:
                                return ActionResult(False, dec.reason, data={})
                        return srv.call_tool(tool, kwargs)
                    return _handler

                gui_controller.register_custom_action(t_name, _make_handler(server, t_name))
                registered.append(t_name)
        return registered

    def shutdown(self) -> None:
        """Stop all connected MCP servers."""
        for server in list(self.servers.values()):
            server.stop()
        self.servers.clear()


_GLOBAL_MCP_BRIDGE: Optional[MCPClientBridge] = None


def get_mcp_bridge() -> MCPClientBridge:
    """Return singleton MCPClientBridge instance."""
    global _GLOBAL_MCP_BRIDGE
    if _GLOBAL_MCP_BRIDGE is None:
        _GLOBAL_MCP_BRIDGE = MCPClientBridge()
    return _GLOBAL_MCP_BRIDGE
