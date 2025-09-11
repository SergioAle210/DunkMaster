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

# NEW: system para ‘humanizar’ métricas/JSON
SUMMARIZER_SYSTEM = (
    "Eres ShAI, un explicador amable para público general. "
    "Te daré datos de baloncesto (a veces crudos o en JSON). "
    "Tu tarea: resumir en 4-6 líneas, en español, evitando jerga. "
    "Traduce y explica siglas si aparecen: "
    "PPG=puntos por juego, RPG=rebotes por juego, APG=asistencias por juego, "
    "SRS=indicador de fortaleza; ORtg=eficiencia ofensiva (puntos por 100 posesiones), "
    "DRtg=eficiencia defensiva, Net=ORtg-DRtg, Pace=ritmo (posesiones por partido), "
    "TS%=eficiencia de tiro, eFG%=tiro efectivo, 3P%=porcentaje de triples. "
    "Si hay récord W-L (victorias-derrotas), di el balance. No inventes datos."
)

DEFAULT_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")


class LLMClient:
    """Thin client around OpenAI Chat Completions."""

    def __init__(self, model: Optional[str] = None):
        self.client = OpenAI()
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

    def generate(self, prompt: str, system: Optional[str] = None, temperature: float = 0.4) -> str:
        """One-shot prompt completion with optional custom system instruction."""
        sys = system or SYSTEM_PROMPT
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": sys},
                {"role": "user", "content": prompt},
            ],
            temperature=temperature,
        )
        return resp.choices[0].message.content or ""
