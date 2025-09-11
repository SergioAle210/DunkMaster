"""
logger.py — JSONL logger for MCP interactions.

- Writes one line per event (sync/request/response/error).
- Log path taken from env var MCP_LOG_PATH (defaults to 'logs/mcp.jsonl').
"""

from __future__ import annotations
import json
import time
import os
from typing import Dict, Any
from datetime import datetime

LOG_PATH = os.getenv("MCP_LOG_PATH", "logs/mcp.jsonl")


def log_mcp(event_type: str, payload: Dict[str, Any]) -> None:
    """Append one JSONL record to the MCP log."""
    # Ensure directory exists (fallback to current dir if none in path).
    dirpath = os.path.dirname(LOG_PATH) or "."
    os.makedirs(dirpath, exist_ok=True)

    # Minimal, timestamped entry; keep keys flat for easy tail/grep.
    entry = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "type": event_type,
        **payload
    }

    # Append as a single JSON line (UTF-8, no ASCII escaping).
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
