# -*- coding: utf-8 -*-
"""
server.py — Minimal HTTP MCP-like server for DunkMaster (Cloud Run friendly).

Exposes a tiny tool catalog and a generic call endpoint so your chatbot can:
- list tools (GET /mcp/tools)
- call a tool by name with JSON args (POST /mcp/call)

This keeps the surface MCP-ish without pulling a full SDK, ideal for demos and grading.
"""

from fastapi import FastAPI
from pydantic import BaseModel
from typing import List, Dict, Any
import os
import uvicorn

app = FastAPI(title="DunkMaster Remote MCP")

# Schemas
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

# Tool catalog (simple text utilities)
TOOLS: List[Tool] = [
    Tool(
        name="echo",
        description="Returns the same text.",
        inputSchema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    ),
    Tool(
        name="uppercase",
        description="Converts text to UPPERCASE.",
        inputSchema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    ),
    Tool(
        name="word_count",
        description="Counts words in the given text.",
        inputSchema={"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    ),
]

# Basic endpoints
@app.get("/")
def root():
    return {"message": "DunkMaster Remote MCP is running.", "docs": "/docs", "tools": "/mcp/tools"}

@app.get("/health")
def health():
    return {"ok": True}

# MCP-like: list tools
@app.get("/mcp/tools")
def mcp_tools() -> Dict[str, Any]:
    return {"tools": [t.model_dump() for t in TOOLS]}

# MCP-like: call a tool by name with arguments
@app.post("/mcp/call")
def mcp_call(req: CallRequest) -> CallResponse:
    name = req.name
    args = req.arguments or {}
    try:
        # Tool: echo
        if name == "echo":
            txt = str(args.get("text", ""))
            return CallResponse(content=[{"type": "text", "text": txt}])
        # Tool: uppercase
        elif name == "uppercase":
            txt = str(args.get("text", ""))
            return CallResponse(content=[{"type": "text", "text": txt.upper()}])
        # Tool: word_count
        elif name == "word_count":
            txt = str(args.get("text", ""))
            wc = len([w for w in txt.split() if w.strip()])
            return CallResponse(content=[{"type": "text", "text": str(wc)}])
        else:
            return CallResponse(content=[{"type": "text", "text": f"Unknown tool: {name}"}], isError=True)
    except Exception as e:
        return CallResponse(content=[{"type": "text", "text": f"Error: {e}"}], isError=True)

if __name__ == "__main__":
    # Cloud Run sets PORT; default to 8000 for local dev
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("server:app", host="0.0.0.0", port=port, reload=False)
