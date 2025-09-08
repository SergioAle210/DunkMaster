# DunkMaster Remote MCP (HTTP)
# English comments. Minimal MCP-like HTTP server for Cloud Run / any cloud.

from fastapi import FastAPI
from pydantic import BaseModel
from typing import List, Dict, Any
import os
import uvicorn

app = FastAPI(title="DunkMaster Remote MCP")


# ---------- Models ----------
class Tool(BaseModel):
    name: str
    description: str
    inputSchema: Dict[str, Any]  # JSON Schema-like shape


class CallRequest(BaseModel):
    name: str
    arguments: Dict[str, Any] = {}


class CallResponse(BaseModel):
    content: List[Dict[str, Any]]  # e.g. [{"type":"text","text":"..."}]
    isError: bool = False


# ---------- Tools catalog ----------
TOOLS: List[Tool] = [
    Tool(
        name="echo",
        description="Returns the same text.",
        inputSchema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    ),
    Tool(
        name="uppercase",
        description="Converts text to UPPERCASE.",
        inputSchema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    ),
    Tool(
        name="word_count",
        description="Counts words in the given text.",
        inputSchema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    ),
]


# ---------- Endpoints ----------
@app.get("/")
def root():
    return {
        "message": "DunkMaster Remote MCP is running.",
        "docs": "/docs",
        "tools": "/mcp/tools",
    }


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/mcp/tools")
def mcp_tools() -> Dict[str, Any]:
    # MCP-like tools listing for a simple HTTP client
    return {"tools": [t.model_dump() for t in TOOLS]}


@app.post("/mcp/call")
def mcp_call(req: CallRequest) -> CallResponse:
    name = req.name
    args = req.arguments or {}
    try:
        if name == "echo":
            txt = str(args.get("text", ""))
            return CallResponse(content=[{"type": "text", "text": txt}])
        elif name == "uppercase":
            txt = str(args.get("text", ""))
            return CallResponse(content=[{"type": "text", "text": txt.upper()}])
        elif name == "word_count":
            txt = str(args.get("text", ""))
            wc = len([w for w in txt.split() if w.strip()])
            return CallResponse(content=[{"type": "text", "text": str(wc)}])
        else:
            return CallResponse(
                content=[{"type": "text", "text": f"Unknown tool: {name}"}],
                isError=True,
            )
    except Exception as e:
        return CallResponse(
            content=[{"type": "text", "text": f"Error: {e}"}], isError=True
        )


if __name__ == "__main__":
    # Cloud Run provides PORT env var
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("server:app", host="0.0.0.0", port=port, reload=False)
