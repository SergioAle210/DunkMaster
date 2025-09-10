"""
llm.py — Minimal wrapper for OpenAI Chat Completions used by DunkMaster.

- Adds a project-wide system instruction (basketball expert persona).
- Reads OPENAI_API_KEY/OPENAI_MODEL from env.
- Stateless: conversation history is provided by the caller.
"""

from typing import List, Dict, Optional
import os
from openai import OpenAI

SYSTEM_PROMPT = (
    "You are DunkMaster, a basketball expert (NBA/FIBA) with special depth "
    "from the Michael Jordan era to the present. Answer clearly and concisely, "
    "citing seasons, teams, players, and milestones when relevant."
)

DEFAULT_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")


class LLMClient:
    """Thin client around OpenAI Chat Completions."""

    def __init__(self, model: Optional[str] = None):
        self.client = OpenAI()            # picks API key from env
        self.model = model or DEFAULT_MODEL

    def ask(self, messages: List[Dict[str, str]], temperature: float = 0.3) -> str:
        """Return assistant text for given chat messages."""
        chat_messages = [{"role": "system", "content": SYSTEM_PROMPT}] + messages
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=chat_messages,
            temperature=temperature,
        )
        return resp.choices[0].message.content or ""