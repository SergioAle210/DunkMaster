import os
import asyncio
from pathlib import Path
from dotenv import load_dotenv
from rich.prompt import Prompt

from dunkmaster.llm import LLMClient
from dunkmaster.memory import Memory
from dunkmaster.orchestrator import Orchestrator

load_dotenv(dotenv_path=Path(".") / ".secrets" / ".venv")
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".env")

BANNER = (
    "DunkMaster 🏀 — Chat natural (OpenAI + MCP).\n"
    "Habla normal. Ejemplos:\n"
    "  - Crea README en demo-repo con 'Proyecto DunkMaster'.\n"
    "  - Agrega una línea y haz commit con 'docs: add note'.\n"
    "  - Muéstrame el contenido del README en demo-repo.\n"
    "  - Muéstrame los últimos 3 commits de demo-repo.\n"
    "  - Enséñame las últimas 10 líneas del log.\n"
    "Escribe 'salir' para terminar."
)

async def main():
    print(BANNER)
    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    llm = LLMClient(model=model)
    mem = Memory()

    default_repo = str(Path.cwd().resolve())
    orch = Orchestrator(default_repo=default_repo)

    while True:
        user = Prompt.ask("[tú]")
        if user.strip().lower() in ("salir","exit","quit"):
            break

        plan = orch.plan(user)

        if plan.get("steps"):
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
                mem.add_user(user)
                err = f"Ocurrió un error ejecutando las acciones: {e}"
                mem.add_assistant(err)
                print("[DunkMaster]", err)
        else:
            mem.add_user(user)
            answer = llm.ask(mem.window())
            mem.add_assistant(answer)
            print("[DunkMaster]", answer)

if __name__ == "__main__":
    asyncio.run(main())
