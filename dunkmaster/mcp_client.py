import shutil
from typing import Optional, Tuple, List

from mcp import ClientSession, StdioServerParameters
from mcp.client.streamable_http import streamablehttp_client
from mcp.client.stdio import stdio_client
import os
from pathlib import Path
import sys

from dunkmaster.logger import log_mcp


def _find_tool_by_keywords(tools, keywords: List[str]) -> Optional[str]:
    """Return the first tool name that contains ALL keywords (case-insensitive)."""
    def ok(name: str) -> bool:
        l = name.lower()
        return all(k.lower() in l for k in keywords)
    for t in tools:
        if ok(t.name):
            return t.name
    return None


class RemoteMCP:
    """Streamable HTTP client for remote MCP."""
    def __init__(self):
        self._client_cm = None
        self._streams: Optional[Tuple] = None
        self.session: Optional[ClientSession] = None
        self.connected = False
        self.url: Optional[str] = None

    async def connect(self, url: str):
        self.url = url
        try:
            self._client_cm = streamablehttp_client(url)
            self._streams = await self._client_cm.__aenter__()
            read_stream, write_stream, _ = self._streams
            self.session = await ClientSession(read_stream, write_stream).__aenter__()
            await self.session.initialize()
            self.connected = True
            log_mcp("sync", {"server": url, "raw": "connected"})
        except Exception as e:
            log_mcp("error", {"server": url, "raw": f"connect failed: {e}"})
            raise

    async def list_tools(self):
        try:
            resp = await self.session.list_tools()
            log_mcp("response", {"server": self.url, "raw": resp.model_dump()})
            return resp
        except Exception as e:
            log_mcp("error", {"server": self.url, "raw": f"list_tools failed: {e}"})
            raise

    async def call_tool(self, name: str, arguments: dict):
        try:
            log_mcp("request", {"server": self.url, "raw": {"name": name, "arguments": arguments}})
            resp = await self.session.call_tool(name, arguments=arguments)
            log_mcp("response", {"server": self.url, "raw": resp.model_dump()})
            return resp
        except Exception as e:
            log_mcp("error", {"server": self.url, "raw": f"call_tool {name} failed: {e}"})
            raise

    async def close(self):
        try:
            if self.session:
                await self.session.__aexit__(None, None, None)
            if self._client_cm:
                await self._client_cm.__aexit__(None, None, None)
        finally:
            self.connected = False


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
            resp = await self.session.list_tools()
            log_mcp("response", {"server": self.name, "raw": resp.model_dump()})
            return resp
        except Exception as e:
            log_mcp("error", {"server": self.name, "raw": f"list_tools failed: {e}"})
            raise

    async def call_tool(self, name: str, arguments: dict):
        try:
            log_mcp("request", {"server": self.name, "raw": {"name": name, "arguments": arguments}})
            resp = await self.session.call_tool(name, arguments=arguments)
            log_mcp("response", {"server": self.name, "raw": resp.model_dump()})
            return resp
        except Exception as e:
            log_mcp("error", {"server": self.name, "raw": f"call_tool {name} failed: {e}"})
            raise

    async def find_tool(self, keywords: List[str]) -> Optional[str]:
        tools = await self.list_tools()
        return _find_tool_by_keywords(tools.tools, keywords)

    async def close(self):
        try:
            if self.session:
                await self.session.__aexit__(None, None, None)
            if self._client_cm:
                await self._client_cm.__aexit__(None, None, None)
        finally:
            self.connected = False

    @staticmethod
    def stats(server_path: str, data_path: str) -> "LocalMCP":
        # strip quotes if the .env had them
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
