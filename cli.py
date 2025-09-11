"""
cli.py — Minimal terminal chat loop for DunkMaster.

- Loads secrets from ./.secrets/.venv and ./.secrets/.env (the latter wins).
- Plans actions with the Orchestrator; executes MCP steps if present.
- Falls back to plain LLM Q&A with rolling memory when no steps are planned.
"""

import os
import asyncio
from pathlib import Path
from dotenv import load_dotenv
from rich.prompt import Prompt

from dunkmaster.llm import LLMClient
from dunkmaster.memory import Memory
from dunkmaster.orchestrator import Orchestrator

# Load env (if both exist, .env overrides .venv)
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".env")

BANNER = (
    "ShAI 🏀 — Chat natural (OpenAI + MCP).\n"
    "Habla normal. Ejemplos:\n"
    "  - Crea README en demo-repo con 'Proyecto ShAI'.\n"
    "  - Agrega una línea y haz commit con 'docs: add note'.\n"
    "  - Muéstrame el contenido del README en demo-repo.\n"
    "  - Muéstrame los últimos 3 commits de demo-repo.\n"
    "  - Enséñame las últimas 10 líneas del log.\n"
    "Escribe 'salir', 'exit' para terminar."
)

async def main():
    print(BANNER)

    # LLM & short-term memory for context
    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    llm = LLMClient(model=model)
    mem = Memory()

    # Default repo = current working directory; the planner can override it
    default_repo = str(Path.cwd().resolve())
    orch = Orchestrator(default_repo=default_repo, autoclose=False)

    while True:
        user = Prompt.ask("[tú]")
        if user.strip().lower() in ("salir", "exit", "quit"):
            break

        # Ask the planner for a strict JSON plan
        plan = orch.plan(user)

        if plan.get("steps"):
            # Execute planned tool calls (filesystem/git/stats/remote)
            try:
                reply, side, results = await orch.execute(plan)
                mem.add_user(user)
                mem.add_assistant(reply)
                print("[DunkMaster]", reply)

                if results:
                    print("\n=== resultados ===")
                    for r in results:
                        print(r)
                    print("==================\n")

                if side:
                    print("--- detalles de ejecución ---")
                    for s in side:
                        print(s)
                    print("-----------------------------\n")

            except Exception as e:
                # Surface any tool/exec error to the user and keep the chat alive
                mem.add_user(user)
                err = f"Ocurrió un error ejecutando las acciones: {e}"
                mem.add_assistant(err)
                print("[DunkMaster]", err)
        else:
            # No actions: plain LLM response with conversation context
            mem.add_user(user)
            answer = llm.ask(mem.window())
            mem.add_assistant(answer)
            print("[DunkMaster]", answer)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
