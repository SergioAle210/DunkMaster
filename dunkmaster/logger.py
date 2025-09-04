import json
import time
import os

LOG_PATH = os.getenv("MCP_LOG_PATH", "logs/mcp.jsonl")

def log_mcp(event_type: str, payload: dict):
    """Append a JSONL log entry for MCP events (sync/request/response/error)."""
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    entry = {"ts": time.time(), "type": event_type, **payload}
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
