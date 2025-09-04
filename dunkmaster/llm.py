# English comments on purpose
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
    """Minimal wrapper around OpenAI Chat Completions.
    We pass a running transcript (Memory.window()) each turn to preserve context.
    The OpenAI Python SDK automatically reads OPENAI_API_KEY from the environment.
    """
    def __init__(self, model: Optional[str] = None):
        self.client = OpenAI()  # uses env or dotenv-loaded secrets
        self.model = model or DEFAULT_MODEL

    def ask(self, messages: List[Dict[str, str]], temperature: float = 0.3) -> str:
        """messages: [{'role': 'user'|'assistant', 'content': '...'}]"""
        # prepend a system instruction to narrow behavior
        chat_messages = [{"role": "system", "content": SYSTEM_PROMPT}] + messages
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=chat_messages,
            temperature=temperature,
        )
        return resp.choices[0].message.content or ""
