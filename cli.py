import os
import asyncio
from pathlib import Path
from dotenv import load_dotenv
from rich.prompt import Prompt

from dunkmaster.llm import LLMClient
from dunkmaster.memory import Memory
from dunkmaster.orchestrator import Orchestrator

# Load both ./.secrets/.venv and ./.secrets/.env (keep secrets out of git)
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".venv")
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".env")

BANNER = (
    "DunkMaster 🏀 — Chat natural (OpenAI + MCP).\n"
    "Escribe tus solicitudes en lenguaje natural. Ejemplos:\n"
    "  - Agrega esta línea al README del repo demo-repo y haz commit: \"Nueva línea\".\n"
    "  - Muéstrame el estado de git del repo actual.\n"
    "  - Enséñame las últimas 10 líneas del log.\n"
    "Escribe 'salir' para terminar."
)

async def main():
    print(BANNER)
    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    llm = LLMClient(model=model)
    mem = Memory()

    # Default repo: current working directory
    default_repo = str(Path.cwd().resolve())
    orch = Orchestrator(default_repo=default_repo)

    while True:
        user = Prompt.ask("[tú]")
        if user.strip().lower() in ("salir","exit","quit"):
            break

        # 1) Ask router for a plan
        plan = orch.plan(user)

        # 2) If plan has steps, execute them; otherwise answer normally
        if plan.get("steps"):
            try:
                reply, side = await orch.execute(plan)
                mem.add_user(user)
                mem.add_assistant(reply)
                print("[DunkMaster]", reply)

                # Print side notes (e.g., what was executed or log tail)
                if side:
                    print("\n--- detalles de ejecución ---")
                    for s in side:
                        print(s)
                    print("-----------------------------\n")

            except Exception as e:
                mem.add_user(user)
                err = f"Ocurrió un error ejecutando las acciones: {e}"
                mem.add_assistant(err)
                print("[DunkMaster]", err)
        else:
            # No actionable plan → regular chat answer
            mem.add_user(user)
            answer = llm.ask(mem.window())
            mem.add_assistant(answer)
            print("[DunkMaster]", answer)

if __name__ == "__main__":
    asyncio.run(main())
