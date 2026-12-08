"""Model Context Protocol (MCP) Client Bridge for J.A.R.V.I.S.

Connects to external MCP servers over JSON-RPC 2.0 (STDIO / HTTP),
discovers external tools, and wires them dynamically into J.A.R.V.I.S.'s ToolRegistry.
"""
from __future__ import annotations

import json
import logging
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from pydantic import BaseModel, create_model

from config import SETTINGS
from gui_controller import ActionResult

logger = logging.getLogger("jarvis.mcp_client")


class MCPToolSchema(BaseModel):
    name: str
    description: str = ""
    parameters: Dict[str, Any] = {}


class MCPServerConnection:
    """Manages an active STDIO JSON-RPC 2.0 connection to an external MCP server."""

    def __init__(self, name: str, command: str, args: List[str], env: Optional[Dict[str, str]] = None) -> None:
        self.name = name
        self.command = command
        self.args = args
        self.env = env
        self.process: Optional[subprocess.Popen] = None
        self._request_id = 0
        self._lock = threading.Lock()
        self.discovered_tools: Dict[str, Dict[str, Any]] = {}

    def start(self) -> bool:
        """Start the MCP server process over STDIO."""
        try:
            cmd = [self.command] + self.args
            self.process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                env=self.env,
            )
            # Perform JSON-RPC initialization handshake
            init_res = self.send_request("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "clientInfo": {"name": "jarvis-mcp-client", "version": "1.0.0"},
            })
            if init_res and "result" in init_res:
                logger.info(f"MCP server '{self.name}' initialized successfully.")
                self.list_tools()
                return True
            return False
        except Exception as exc:
            logger.warning(f"Failed to start MCP server '{self.name}': {exc}")
            return False

    def send_request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """Send a JSON-RPC 2.0 request and wait for the response."""
        if not self.process or not self.process.stdin or not self.process.stdout:
            return None

        with self._lock:
            self._request_id += 1
            payload = {
                "jsonrpc": "2.0",
                "id": self._request_id,
                "method": method,
                "params": params or {},
            }
            try:
                line = json.dumps(payload) + "\n"
                self.process.stdin.write(line)
                self.process.stdin.flush()

                # Read JSON response line
                resp_line = self.process.stdout.readline()
                if resp_line:
                    return json.loads(resp_line.strip())
            except Exception as exc:
                logger.warning(f"MCP server '{self.name}' JSON-RPC error on {method}: {exc}")
        return None

    def list_tools(self) -> List[Dict[str, Any]]:
        """Query server for available tools."""
        res = self.send_request("tools/list")
        tools_list: List[Dict[str, Any]] = []
        if res and "result" in res:
            tools_list = res["result"].get("tools", [])
            for t in tools_list:
                t_name = t.get("name", "")
                if t_name:
                    self.discovered_tools[t_name] = t
        return tools_list

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> ActionResult:
        """Call an external tool provided by this MCP server."""
        res = self.send_request("tools/call", {"name": tool_name, "arguments": arguments})
        if not res:
            return ActionResult(False, f"MCP server '{self.name}' returned no response for '{tool_name}'.", data={})

        if "error" in res:
            err_msg = res["error"].get("message", "Unknown error")
            return ActionResult(False, f"MCP tool '{tool_name}' failed: {err_msg}", data=res["error"])

        result_data = res.get("result", {})
        content = result_data.get("content", [])
        text_out = "\n".join(c.get("text", "") for c in content if c.get("type") == "text") or str(result_data)
        return ActionResult(True, text_out, data=result_data)

    def stop(self) -> None:
        """Terminate server process cleanly."""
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

    def register_server(self, name: str, command: str, args: List[str], env: Optional[Dict[str, str]] = None) -> bool:
        """Register and start an MCP server."""
        server = MCPServerConnection(name, command, args, env)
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
                if cmd:
                    if self.register_server(name, cmd, args, env):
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
