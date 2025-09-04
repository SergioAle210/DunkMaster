# English comments on purpose
"""
DunkMaster Remote MCP — minimal Streamable HTTP server.

Transport: Streamable HTTP (MCP). Exposes lightweight, non-trivial-but-safe tools:
  - ping()        : simple reachability check
  - time_now()    : current ISO8601 timestamp
  - nba_trivia()  : random basketball trivia (static list)

Run:
  python remote_mcp/server.py
→ http://localhost:8000/mcp
"""

import contextlib
import os
import random
from datetime import datetime, timezone
from typing import TypedDict

from starlette.applications import Starlette
from starlette.routing import Mount

from mcp.server.fastmcp import FastMCP, Context
from mcp.server.session import ServerSession


# ---------- App state and MCP server ----------

class AppCtx(TypedDict):
    # room for future state if needed
    ready: bool

mcp = FastMCP("DunkMaster Remote MCP")

@contextlib.asynccontextmanager
async def lifespan(_server: FastMCP):
    ctx: AppCtx = {"ready": True}
    try:
        yield ctx
    finally:
        pass

mcp.settings.lifespan = lifespan  # attach typed lifespan to server


# ---------- Tools ----------

@mcp.tool()
def ping(ctx: Context[ServerSession, AppCtx]) -> dict:
    """Return a heartbeat payload."""
    return {"ok": True, "server": "DunkMaster Remote MCP"}

@mcp.tool()
def time_now(ctx: Context[ServerSession, AppCtx]) -> dict:
    """Return current timestamp (UTC) in ISO8601."""
    return {"utc": datetime.now(timezone.utc).isoformat()}

TRIVIA = [
    # Keep trivia harmless and broadly known
    "Michael Jordan won six NBA championships with the Chicago Bulls.",
    "The NBA introduced the three-point line in the 1979–80 season.",
    "Kareem Abdul-Jabbar was the all-time leading scorer for decades before LeBron passed him.",
    "The shot clock in the NBA is 24 seconds.",
]

@mcp.tool()
def nba_trivia(ctx: Context[ServerSession, AppCtx]) -> dict:
    """Return a random basketball trivia string."""
    return {"trivia": random.choice(TRIVIA)}


# ---------- Build ASGI app and run ----------

# Mount Streamable HTTP under "/" (the app itself exposes /mcp routes).
app = Starlette(
    routes=[
        Mount("/", app=mcp.streamable_http_app()),
    ]
)

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8000"))
    # IMPORTANT: pass the ASGI 'app' object, not an import string.
    uvicorn.run(app, host="0.0.0.0", port=port, reload=False)
