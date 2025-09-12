# -*- coding: utf-8 -*-
"""
MCP clients for DunkMaster:
- LocalMCP (STDIO): spawn official MCP servers (filesystem/git) or your local stats MCP.
- RemoteMCP (HTTP): minimal client for your Cloud Run FastAPI MCP.
- JsonRpcMCP (HTTP JSON-RPC 2.0): SDK-free client for your local HTTP MCP.
"""

import os
import sys
import shutil
from pathlib import Path
from typing import Optional, Tuple, List, Dict, Any

import httpx  # HTTP client for the remote/local HTTP MCPs

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from dunkmaster.logger import log_mcp


def _find_tool_by_keywords(tools, keywords: List[str]) -> Optional[str]:
    """Return the first tool name that contains ALL keywords (case-insensitive)."""
    def ok(name: str) -> bool:
        l = name.lower()
        return all(k.lower() in l for k in keywords)
    for t in tools:
        # t may be a pydantic model (local MCP) or a dict (HTTP MCP)
        name = getattr(t, "name", None) or t.get("name")  # type: ignore[arg-type]
        if name and ok(name):
            return name
    return None


class RemoteMCP:
    """
    Minimal HTTP client for the remote MCP (FastAPI on Cloud Run).
    Endpoints:
      - GET  /mcp/tools -> {"tools":[...]}
      - POST /mcp/call  -> {"content":[{"type":"text","text":"..."}], "isError": false}
    API mirrors local client: connect(), list_tools(), call_tool(), find_tool().
    """
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session: Optional[httpx.AsyncClient] = None
        self.connected = False
        self._tools: List[Dict[str, Any]] = []

    # Connect and fetch tools
    async def connect(self):
        try:
            self.session = httpx.AsyncClient(timeout=30.0)
            r = await self.session.get(f"{self.base_url}/mcp/tools")
            r.raise_for_status()
            data = r.json()
            self._tools = data.get("tools", [])
            self.connected = True
            log_mcp("sync", {"server": "remote", "raw": "connected"})
        except Exception as e:
            log_mcp("error", {"server": "remote", "raw": f"connect failed: {e}"})
            raise

    # Disconnect
    async def disconnect(self):
        try:
            if self.session:
                await self.session.aclose()
        finally:
            self.connected = False

    # List available tools
    async def list_tools(self) -> List[Dict[str, Any]]:
        try:
            log_mcp("request", {"server": "remote", "raw": {"op": "list_tools"}})
            out = list(self._tools)
            log_mcp("response", {"server": "remote", "raw": {"tools": out}})
            return out
        except Exception as e:
            log_mcp("error", {"server": "remote", "raw": f"list_tools failed: {e}"})
            raise

    # Find a tool by keywords (all keywords must be present in the name)
    async def find_tool(self, keywords: List[str]) -> Optional[str]:
        return _find_tool_by_keywords(self._tools, keywords)

    # Call a tool by name with arguments
    async def call_tool(self, name: str, arguments: Dict[str, Any]):
        try:
            payload = {"name": name, "arguments": arguments}
            log_mcp("request", {"server": "remote", "raw": payload})
            r = await self.session.post(f"{self.base_url}/mcp/call", json=payload)  # type: ignore[union-attr]
            r.raise_for_status()
            data = r.json()
            log_mcp("response", {"server": "remote", "raw": data})
            return data
        except Exception as e:
            log_mcp("error", {"server": "remote", "raw": f"call_tool {name} failed: {e}"})
            raise

# Local MCP via STDIO (official servers or your stats MCP)
class LocalMCP:
    """STDIO client to spawn official servers via npx (filesystem) or python module (git), and your stats MCP."""
    def __init__(self, name: str, command: str, args: List[str]):
        self.name = name
        self.params = StdioServerParameters(command=command, args=args, env=None)
        self._client_cm = None
        self.session: Optional[ClientSession] = None
        self.connected = False

    # Filesystem MCP via npx -y @modelcontextprotocol/server-filesystem <root>
    @staticmethod
    def filesystem(root: str) -> "LocalMCP":
        # Pass allowed directories as positional args (no flags)
        return LocalMCP("filesystem", "npx", ["-y", "@modelcontextprotocol/server-filesystem", root])

    # Git MCP via python -m mcp_server_git
    @staticmethod
    def git(repo: str) -> "LocalMCP":
        # python -m mcp_server_git --repository <repo>
        return LocalMCP("git", "python", ["-m", "mcp_server_git", "--repository", repo])

    # Your stats MCP via python -m your_module <server_path> --data <data_path>
    @staticmethod
    def stats(server_path: str, data_path: str) -> "LocalMCP":
        # Normalize quotes and resolve to absolute paths
        server_path = server_path.strip().strip('"').strip("'")
        data_path = data_path.strip().strip('"').strip("'")
        sp = str(Path(server_path).expanduser().resolve())
        dp = str(Path(data_path).expanduser().resolve())
        if not Path(sp).exists():
            raise RuntimeError(f"Stats MCP server not found: {sp}")
        if not Path(dp).exists():
            raise RuntimeError(f"Stats data folder not found: {dp}")
        return LocalMCP("stats", sys.executable, [sp, "--data", dp])

    # Connect and initialize the MCP server
    async def connect(self):
        try:
            if not shutil.which(self.params.command):
                raise RuntimeError(f"{self.params.command} not found on PATH")
            self._client_cm = stdio_client(self.params)
            read_stream, write_stream = await self._client_cm.__aenter__()
            self.session = await ClientSession(read_stream, write_stream).__aenter__()
            await self.session.initialize()
            self.connected = True
            log_mcp("sync", {"server": self.name, "raw": "connected"})
        except Exception as e:
            log_mcp("error", {"server": self.name, "raw": f"connect failed: {e}"})
            raise

    # List available tools
    async def list_tools(self):
        try:
            resp = await self.session.list_tools()  # type: ignore[union-attr]
            log_mcp("response", {"server": self.name, "raw": resp.model_dump()})
            return resp
        except Exception as e:
            log_mcp("error", {"server": self.name, "raw": f"list_tools failed: {e}"})
            raise

    # Call a tool by name with arguments
    async def call_tool(self, name: str, arguments: dict):
        try:
            log_mcp("request", {"server": self.name, "raw": {"name": name, "arguments": arguments}})
            resp = await self.session.call_tool(name, arguments=arguments)  # type: ignore[union-attr]
            log_mcp("response", {"server": self.name, "raw": resp.model_dump()})
            return resp
        except Exception as e:
            log_mcp("error", {"server": self.name, "raw": f"call_tool {name} failed: {e}"})
            raise

    # Find a tool by keywords (all keywords must be present in the name)
    async def find_tool(self, keywords: List[str]) -> Optional[str]:
        tools = await self.list_tools()
        return _find_tool_by_keywords(tools.tools, keywords)  # type: ignore[attr-defined]

    # Close the MCP session and process
    async def close(self):
        try:
            if self.session:
                await self.session.__aexit__(None, None, None)
            if self._client_cm:
                await self._client_cm.__aexit__(None, None, None)
        finally:
            self.connected = False


class JsonRpcMCP:
    """HTTP JSON-RPC 2.0 client (no MCP SDK)."""
    def __init__(self, url: str, server_name: str = "stats-jsonrpc"):
        self.url = url.rstrip("/")
        self.server_name = server_name
        self.session: httpx.AsyncClient | None = None
        self.connected = False
        self._id = 0
        self._tools: List[Dict[str, Any]] = []

    # Low-level JSON-RPC call
    async def _rpc(self, method: str, params: dict) -> dict:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        log_mcp("request", {"server": self.server_name, "raw": payload})
        r = await self.session.post(self.url, json=payload)  # type: ignore[union-attr]
        r.raise_for_status()
        data = r.json()
        if "error" in data:
            log_mcp("response", {"server": self.server_name, "raw": data})
            raise RuntimeError(str(data["error"]))
        res = data.get("result", {})
        log_mcp("response", {"server": self.server_name, "raw": res})
        return res

    # Connect and fetch tools
    async def connect(self):
        self.session = httpx.AsyncClient(timeout=30.0)
        await self._rpc("initialize", {})
        tools = await self._rpc("tools/list", {})
        self._tools = tools.get("tools", [])
        self.connected = True
        log_mcp("sync", {"server": self.server_name, "raw": "connected"})

    # List available tools
    async def list_tools(self):
        return {"tools": self._tools}

    # Find a tool by keywords (all keywords must be present in the name)
    async def find_tool(self, keywords: List[str]) -> Optional[str]:
        return _find_tool_by_keywords(self._tools, keywords)

    # Call a tool by name with arguments
    async def call_tool(self, name: str, arguments: dict):
        return await self._rpc("tools/call", {"name": name, "arguments": arguments})

    # Close the MCP session
    async def close(self):
        try:
            await self._rpc("shutdown", {})
        finally:
            if self.session:
                await self.session.aclose()
            self.connected = False
