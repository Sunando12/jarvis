"""Unit tests for the Model Context Protocol (MCP) Client Bridge."""
from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from mcp_client.bridge import MCPClientBridge, MCPServerConnection


class TestMCPClientBridge(unittest.TestCase):
    def test_mcp_server_connection_initialize_and_tools_list(self) -> None:
        conn = MCPServerConnection("weather_server", "node", ["weather.js"])

        # Mock JSON-RPC responses for initialize and tools/list
        def fake_send_request(method: str, params: dict = None):
            if method == "initialize":
                return {"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "test"}}}
            elif method == "tools/list":
                return {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "result": {
                        "tools": [
                            {"name": "get_forecast", "description": "Fetch weather forecast for city"},
                            {"name": "get_alerts", "description": "Fetch weather alerts"},
                        ]
                    },
                }
            elif method == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "result": {"content": [{"type": "text", "text": "Tokyo: 18°C, Sunny"}]},
                }
            return None

        conn.send_request = fake_send_request

        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_popen.return_value = mock_proc
            started = conn.start()
            self.assertTrue(started)
            self.assertEqual(len(conn.discovered_tools), 2)
            self.assertIn("get_forecast", conn.discovered_tools)

            # Test calling tool
            res = conn.call_tool("get_forecast", {"city": "Tokyo"})
            self.assertTrue(res.ok)
            self.assertIn("Tokyo: 18°C", res.message)

    def test_mcp_bridge_lifecycle_and_tool_aggregation(self) -> None:
        bridge = MCPClientBridge()

        mock_server = MagicMock()
        mock_server.name = "mock_calc"
        mock_server.discovered_tools = {
            "add": {"name": "add", "description": "Add two numbers"},
            "sub": {"name": "sub", "description": "Subtract two numbers"},
        }

        bridge.servers["mock_calc"] = mock_server

        all_tools = bridge.get_all_tools()
        self.assertEqual(len(all_tools), 2)
        tool_names = [t[0] for t in all_tools]
        self.assertIn("add", tool_names)
        self.assertIn("sub", tool_names)

        # Shutdown terminates all servers
        bridge.shutdown()
        mock_server.stop.assert_called_once()
        self.assertEqual(len(bridge.servers), 0)


if __name__ == "__main__":
    unittest.main()
