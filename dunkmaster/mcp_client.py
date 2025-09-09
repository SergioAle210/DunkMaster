# -*- coding: utf-8 -*-
"""
MCP clients for DunkMaster:
- LocalMCP: STDIO clients for official servers (filesystem/git) and your local stats MCP.
- RemoteMCP (HTTP): minimal HTTP client for the remote MCP (Cloud Run FastAPI server).
"""

import os
import sys
import shutil
from pathlib import Path
from typing import Optional, Tuple, List, Dict, Any

import httpx  # HTTP client for the remote MCP

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from dunkmaster.logger import log_mcp


# ----------------------- helpers -----------------------


def _find_tool_by_keywords(tools, keywords: List[str]) -> Optional[str]:
    """Return the first tool name that contains ALL keywords (case-insensitive)."""

    def ok(name: str) -> bool:
        l = name.lower()
        return all(k.lower() in l for k in keywords)

    for t in tools:
        # t can be pydantic models (local MCP) or dicts (remote MCP)
        name = getattr(t, "name", None) or t.get("name")  # type: ignore[arg-type]
        if name and ok(name):
            return name
    return None


# ----------------------- Remote MCP (HTTP) -----------------------


class RemoteMCP:
    """
    Minimal HTTP-based MCP client for your Cloud Run FastAPI server.
    The server exposes:
      - GET  /mcp/tools  -> {"tools":[{"name":...,"description":...,"inputSchema":{...}}, ...]}
      - POST /mcp/call   -> {"content":[{"type":"text","text":"..."}], "isError": false}

    We keep the API similar(ish) to the local MCP client: connect(), list_tools(), call_tool(), find_tool().
    """

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session: Optional[httpx.AsyncClient] = None
        self.connected = False
        self._tools: List[Dict[str, Any]] = []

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

    async def disconnect(self):
        try:
            if self.session:
                await self.session.aclose()
        finally:
            self.connected = False

    async def list_tools(self) -> List[Dict[str, Any]]:
        try:
            log_mcp("request", {"server": "remote", "raw": {"op": "list_tools"}})
            # cached tools
            out = list(self._tools)
            log_mcp("response", {"server": "remote", "raw": {"tools": out}})
            return out
        except Exception as e:
            log_mcp("error", {"server": "remote", "raw": f"list_tools failed: {e}"})
            raise

    async def find_tool(self, keywords: List[str]) -> Optional[str]:
        return _find_tool_by_keywords(self._tools, keywords)

    async def call_tool(self, name: str, arguments: Dict[str, Any]):
        try:
            payload = {"name": name, "arguments": arguments}
            log_mcp("request", {"server": "remote", "raw": payload})
            r = await self.session.post(f"{self.base_url}/mcp/call", json=payload)  # type: ignore[union-attr]
            r.raise_for_status()
            data = r.json()
            log_mcp("response", {"server": "remote", "raw": data})
            return data  # {"content":[{"type":"text","text":"..."}], "isError": false}
        except Exception as e:
            log_mcp(
                "error", {"server": "remote", "raw": f"call_tool {name} failed: {e}"}
            )
            raise


# ----------------------- Local MCP (STDIO) -----------------------


class LocalMCP:
    """STDIO client that spawns official servers via npx (filesystem) or python module (git)."""

    def __init__(self, name: str, command: str, args: List[str]):
        self.name = name
        self.params = StdioServerParameters(command=command, args=args, env=None)
        self._client_cm = None
        self.session: Optional[ClientSession] = None
        self.connected = False

    @staticmethod
    def filesystem(root: str) -> "LocalMCP":
        # Correct invocation: pass allowed directories as positional args (no flags).
        return LocalMCP(
            "filesystem",
            "npx",
            ["-y", "@modelcontextprotocol/server-filesystem", root],
        )

    @staticmethod
    def git(repo: str) -> "LocalMCP":
        # Official Git server is Python-based: python -m mcp_server_git --repository <repo>
        return LocalMCP(
            "git",
            "python",
            ["-m", "mcp_server_git", "--repository", repo],
        )

    @staticmethod
    def stats(server_path: str, data_path: str) -> "LocalMCP":
        # Strip quotes if the .env had them
        server_path = server_path.strip().strip('"').strip("'")
        data_path = data_path.strip().strip('"').strip("'")

        sp = str(Path(server_path).expanduser().resolve())
        dp = str(Path(data_path).expanduser().resolve())

        if not Path(sp).exists():
            raise RuntimeError(f"Stats MCP server not found: {sp}")
        if not Path(dp).exists():
            raise RuntimeError(f"Stats data folder not found: {dp}")

        # Use the same interpreter as the chatbot's venv:
        return LocalMCP(
            "stats",
            sys.executable,
            [sp, "--data", dp],
        )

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

    async def list_tools(self):
        try:
            resp = await self.session.list_tools()  # type: ignore[union-attr]
            log_mcp("response", {"server": self.name, "raw": resp.model_dump()})
            return resp
        except Exception as e:
            log_mcp("error", {"server": self.name, "raw": f"list_tools failed: {e}"})
            raise

    async def call_tool(self, name: str, arguments: dict):
        try:
            log_mcp(
                "request",
                {"server": self.name, "raw": {"name": name, "arguments": arguments}},
            )
            resp = await self.session.call_tool(name, arguments=arguments)  # type: ignore[union-attr]
            log_mcp("response", {"server": self.name, "raw": resp.model_dump()})
            return resp
        except Exception as e:
            log_mcp(
                "error", {"server": self.name, "raw": f"call_tool {name} failed: {e}"}
            )
            raise

    async def find_tool(self, keywords: List[str]) -> Optional[str]:
        tools = await self.list_tools()
        return _find_tool_by_keywords(tools.tools, keywords)  # type: ignore[attr-defined]

    async def close(self):
        try:
            if self.session:
                await self.session.__aexit__(None, None, None)
            if self._client_cm:
                await self._client_cm.__aexit__(None, None, None)
        finally:
            self.connected = False

class JsonRpcMCP:
    """HTTP JSON-RPC 2.0 client without MCP SDK."""
    def __init__(self, url: str, server_name: str = "stats-jsonrpc"):
        self.url = url.rstrip("/")
        self.server_name = server_name
        self.session: httpx.AsyncClient | None = None
        self.connected = False
        self._id = 0
        self._tools = []

    async def _rpc(self, method: str, params: dict) -> dict:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        from dunkmaster.logger import log_mcp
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

    async def connect(self):
        self.session = httpx.AsyncClient(timeout=30.0)
        await self._rpc("initialize", {})
        tools = await self._rpc("tools/list", {})
        self._tools = tools.get("tools", [])
        self.connected = True
        from dunkmaster.logger import log_mcp
        log_mcp("sync", {"server": self.server_name, "raw": "connected"})

    async def list_tools(self):
        return {"tools": self._tools}

    async def find_tool(self, keywords):
        def ok(name: str) -> bool:
            l = name.lower()
            return all(k.lower() in l for k in keywords)
        for t in self._tools:
            n = t.get("name")
            if n and ok(n):
                return n
        return None

    async def call_tool(self, name: str, arguments: dict):
        return await self._rpc("tools/call", {"name": name, "arguments": arguments})

    async def close(self):
        try:
            await self._rpc("shutdown", {})
        finally:
            if self.session:
                await self.session.aclose()
            self.connected = False