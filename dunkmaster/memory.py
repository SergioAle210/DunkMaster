"""
memory.py — Minimal in-process conversation memory.

- Stores a rolling transcript for context in the CLI.
- Stateless across runs (no persistence); callers decide how many turns to send.
- Keep messages lightweight to control token usage.
"""

from typing import List, Dict


class Memory:
    """Local rolling transcript used by the CLI for context and telemetry."""
    def __init__(self):
        self.messages: List[Dict[str, str]] = []

    def add_user(self, text: str) -> None:
        """Append a user turn."""
        self.messages.append({"role": "user", "content": text})

    def add_assistant(self, text: str) -> None:
        """Append an assistant turn."""
        self.messages.append({"role": "assistant", "content": text})

    def window(self, k: int = 20) -> List[Dict[str, str]]:
        """Return the last k messages (tune k to balance context vs token cost)."""
        return self.messages[-k:]
