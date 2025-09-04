# English comments
from typing import Optional, Tuple
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from dunkmaster.logger import log_mcp

class RemoteMCP:
    """Thin async wrapper for MCP Streamable HTTP client session."""
    def __init__(self):
        self._client_cm = None
        self._streams: Optional[Tuple] = None
        self.session: Optional[ClientSession] = None
        self.connected = False
        self.url: Optional[str] = None

    async def connect(self, url: str):
        """Connect to a remote MCP server (e.g., http://localhost:8000/mcp)."""
        self.url = url
        self._client_cm = streamablehttp_client(url)
        self._streams = await self._client_cm.__aenter__()
        read_stream, write_stream, _ = self._streams  # transport returns (read, write, closer/task)
        self.session = await ClientSession(read_stream, write_stream).__aenter__()
        await self.session.initialize()
        self.connected = True
        log_mcp("sync", {"server": url, "raw": "connected"})

    async def list_tools(self):
        """Return ToolListResponse."""
        resp = await self.session.list_tools()
        log_mcp("response", {"server": self.url, "raw": resp.model_dump()})
        return resp

    async def call_tool(self, name: str, arguments: dict):
        """Call a tool by name with JSON arguments."""
        log_mcp("request", {"server": self.url, "raw": {"name": name, "arguments": arguments}})
        resp = await self.session.call_tool(name, arguments=arguments)
        log_mcp("response", {"server": self.url, "raw": resp.model_dump()})
        return resp

    async def close(self):
        """Gracefully close MCP session/streams."""
        try:
            if self.session:
                await self.session.__aexit__(None, None, None)
            if self._client_cm:
                await self._client_cm.__aexit__(None, None, None)
        finally:
            self.connected = False
