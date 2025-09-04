"""
DunkMaster — Terminal chat client using OpenAI Chat Completions + MCP remote.
Spanish CLI, English code comments.

Commands:
  :help
  :model <name>                 Switch model (e.g., gpt-4.1-mini)
  :mcp.connect <url>            Connect to remote MCP (Streamable HTTP), e.g., http://localhost:8000/mcp
  :mcp.tools                    List available MCP tools
  :mcp.call <tool> <json-args>  Call a tool with JSON args, e.g., :mcp.call time_now {}
  :quit                         Exit
"""
import os
import asyncio
import json
from pathlib import Path
from rich.prompt import Prompt
from dotenv import load_dotenv

from dunkmaster.llm import LLMClient
from dunkmaster.memory import Memory
from dunkmaster.mcp_client import RemoteMCP

# Load both ./.secrets/.venv and ./.secrets/.env (do not commit these files)
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".venv")
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".env")

BANNER = "DunkMaster 🏀 — Chat en terminal (OpenAI). Escribe ':help' para ver comandos."

def print_help():
    print("""
Comandos:
  :help
  :model <name>                 Cambia de modelo (p. ej., gpt-4.1-mini)
  :mcp.connect <url>            Conecta a un servidor MCP remoto (HTTP)
  :mcp.tools                    Lista herramientas MCP disponibles
  :mcp.call <tool> <json-args>  Llama una herramienta MCP con JSON (ej.: :mcp.call time_now {})
  :quit                         Salir
""")

async def main():
    print(BANNER)
    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    llm = LLMClient(model=model)
    mem = Memory()
    mcp = RemoteMCP()

    while True:
        user = Prompt.ask("[tú]")
        if user.strip() in (":quit", ":salir", ":q", ":exit"):
            break
        if user.strip() == ":help":
            print_help()
            continue

        # Switch model
        if user.startswith(":model "):
            name = user.split(" ", 1)[1].strip()
            os.environ["OPENAI_MODEL"] = name
            llm = LLMClient(model=name)
            print(f"✔ Modelo establecido: {name}")
            continue

        # Connect to Remote MCP
        if user.startswith(":mcp.connect "):
            url = user.split(" ", 1)[1].strip()
            try:
                await mcp.connect(url)
                print(f"✔ MCP conectado a: {url}")
            except Exception as e:
                print(f"✖ No se pudo conectar MCP: {e}")
            continue

        # List tools
        if user.strip() == ":mcp.tools":
            if not mcp.connected:
                print("Conéctate primero: :mcp.connect http://localhost:8000/mcp")
                continue
            tools = await mcp.list_tools()
            names = [t.name for t in tools.tools]
            print("Herramientas MCP:", ", ".join(names) if names else "(ninguna)")
            continue

        # Call tool
        if user.startswith(":mcp.call "):
            if not mcp.connected:
                print("Conéctate primero: :mcp.connect http://localhost:8000/mcp")
                continue
            try:
                _, rest = user.split(" ", 1)
                tool, arg_str = rest.split(" ", 1)
                args = json.loads(arg_str)
            except Exception:
                print("Uso: :mcp.call <tool> <json-args>")
                continue
            try:
                result = await mcp.call_tool(tool, args)
                # Print textual content when present; otherwise, dump structured
                txt = ""
                if result.content:
                    block = result.content[0]
                    txt = getattr(block, "text", "") or str(block)
                print("⮕ Resultado MCP:", result.structuredContent or txt or result.model_dump())
            except Exception as e:
                print(f"✖ Error al llamar herramienta: {e}")
            continue

        # Regular LLM conversation
        mem.add_user(user)
        answer = llm.ask(mem.window())
        mem.add_assistant(answer)
        print("[DunkMaster]", answer)

    await mcp.close()

if __name__ == "__main__":
    asyncio.run(main())