# -*- coding: utf-8 -*-
"""
DunkMaster — Terminal chat client using OpenAI Chat Completions + MCP (HTTP/STDIO).
"""
import os
import asyncio
import json
import subprocess
from pathlib import Path
from rich.prompt import Prompt
from dotenv import load_dotenv

from dunkmaster.llm import LLMClient
from dunkmaster.memory import Memory
from dunkmaster.mcp_client import RemoteMCP, LocalMCP
from dunkmaster.logger import LOG_PATH

# Load both ./.secrets/.venv and ./.secrets/.env
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".venv")
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".env")

BANNER = "DunkMaster 🏀 — Chat en terminal (OpenAI + MCP). Escribe ':help' para ver comandos."

def print_help():
    print("""
Comandos:
  :help
  :model <name>                 Cambia de modelo (p. ej., gpt-4.1-mini)
  :mcp.connect <url>            Conecta a un servidor MCP remoto (HTTP)
  :mcp.tools                    Lista herramientas del último MCP conectado
  :mcp.call <tool> <json-args>  Llama una herramienta del último MCP
  :mcp.fs <root>                Lanza y conecta Filesystem MCP oficial (local, stdio)
  :mcp.git <repo>               Lanza y conecta Git MCP oficial (local, stdio)
  :demo.git <repo>              Escenario: init + README + add + commit usando FS/Git MCP
  :log                          Muestra la ruta del log
  :log.tail                     Muestra las últimas 20 líneas del log
  :quit                         Salir
""")

def ensure_git_repo(repo_path: str):
    """Ensure 'repo_path' is a valid git repo. If not, run 'git init'."""
    p = Path(repo_path)
    p.mkdir(parents=True, exist_ok=True)
    if not (p / ".git").exists():
        # Windows-friendly 'git init'
        subprocess.run(["git", "init", str(p)], check=True)


async def main():
    print(BANNER)
    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    llm = LLMClient(model=model)
    mem = Memory()

    current_mcp = None
    fs_mcp = None
    git_mcp = None

    while True:
        user = Prompt.ask("[tú]")
        if user.strip() in (":quit", ":salir", ":q", ":exit"):
            break
        if user.strip() == ":help":
            print_help(); continue

        if user.strip() == ":log":
            print(f"Log MCP: {LOG_PATH}")
            print("(Usa ':log.tail' para ver las últimas líneas)")
            continue

        if user.strip() == ":log.tail":
            try:
                p = Path(LOG_PATH)
                if not p.exists():
                    print("Aún no hay log. Ejecuta primero comandos MCP.")
                else:
                    lines = p.read_text(encoding="utf-8").strip().splitlines()[-20:]
                    print("\n".join(lines) if lines else "(sin entradas)")
            except Exception as e:
                print(f"No se pudo leer el log: {e}")
            continue

        if user.startswith(":model "):
            name = user.split(" ", 1)[1].strip()
            os.environ["OPENAI_MODEL"] = name
            llm = LLMClient(model=name)
            print(f"✔ Modelo establecido: {name}")
            continue

        if user.startswith(":mcp.connect "):
            url = user.split(" ", 1)[1].strip()
            try:
                current_mcp = RemoteMCP()
                await current_mcp.connect(url)
                print(f"✔ MCP (HTTP) conectado: {url}")
            except Exception as e:
                print(f"✖ No se pudo conectar MCP (HTTP): {e}")
            continue

        if user.startswith(":mcp.fs "):
            root = user.split(" ", 1)[1].strip()
            try:
                fs_mcp = LocalMCP.filesystem(root)
                await fs_mcp.connect()
                current_mcp = fs_mcp
                tools = await fs_mcp.list_tools()
                print(f"✔ Filesystem MCP listo (root={root}). Herramientas: " +
                      ", ".join([t.name for t in tools.tools]))
            except Exception as e:
                print(f"✖ No se pudo lanzar Filesystem MCP: {e}")
            continue

        if user.startswith(":mcp.git "):
            repo = user.split(" ", 1)[1].strip()
            try:
                ensure_git_repo(repo)  # <-- ensure '.git' exists BEFORE spawning MCP server
                git_mcp = LocalMCP.git(repo)
                await git_mcp.connect()
                current_mcp = git_mcp
                tools = await git_mcp.list_tools()
                print(f"✔ Git MCP listo (repo={repo}). Herramientas: " +
                      ", ".join([t.name for t in tools.tools]))
            except Exception as e:
                print(f"✖ No se pudo lanzar Git MCP: {e}")
            continue

        if user.strip() == ":mcp.tools":
            if not current_mcp or not current_mcp.connected:
                print("Conéctate primero a un MCP: :mcp.connect URL ó :mcp.fs ó :mcp.git")
                continue
            tools = await current_mcp.list_tools()
            print("Herramientas:", ", ".join([t.name for t in tools.tools]) or "(ninguna)")
            continue

        if user.startswith(":mcp.call "):
            if not current_mcp or not current_mcp.connected:
                print("Conéctate primero a un MCP: :mcp.connect URL ó :mcp.fs ó :mcp.git")
                continue
            try:
                _, rest = user.split(" ", 1)
                tool, arg_str = rest.split(" ", 1)
                args = json.loads(arg_str)
            except Exception:
                print("Uso: :mcp.call <tool> <json-args>")
                continue
            try:
                result = await current_mcp.call_tool(tool, args)
                txt = ""
                if getattr(result, "content", None):
                    block = result.content[0]
                    txt = getattr(block, "text", "") or str(block)
                print("⮕ Resultado MCP:", getattr(result, "structuredContent", None) or txt or result.model_dump())
            except Exception as e:
                print(f"✖ Error al llamar herramienta: {e}")
            continue

        if user.startswith(":demo.git "):
            repo = user.split(" ", 1)[1].strip()

            # 1) Git MCP (asegura repo)
            try:
                ensure_git_repo(repo)
                if not git_mcp or not git_mcp.connected:
                    git_mcp = LocalMCP.git(repo)
                    await git_mcp.connect()
                init_tool = await git_mcp.find_tool(["init"])  # puede no existir
                if init_tool:
                    await git_mcp.call_tool(init_tool, {})
                    print(f"✔ Repo inicializado con '{init_tool}'")
                else:
                    print("ℹ No encontré 'init' (si ya es repo git, es normal).")
            except Exception as e:
                print(f"✖ Git MCP error: {e}"); continue

            # 2) Filesystem MCP en el mismo repo
            try:
                if not fs_mcp or not fs_mcp.connected:
                    fs_mcp = LocalMCP.filesystem(repo)
                    await fs_mcp.connect()
            except Exception as e:
                print(f"✖ Filesystem MCP error: {e}"); continue

            # 3) Crear README vía FS
            try:
                write_tool = await fs_mcp.find_tool(["write", "file"]) or await fs_mcp.find_tool(["write"])
                if not write_tool:
                    print("✖ No hallé herramienta para escribir archivos en Filesystem MCP."); continue
                readme_text = "# DunkMaster Demo\n\nCreated via Filesystem MCP.\n"
                await fs_mcp.call_tool(write_tool, {"path": "README.md", "content": readme_text})
                print(f"✔ README.md creado con '{write_tool}'")
            except Exception as e:
                print(f"✖ Error creando README: {e}"); continue

            # 4) add + commit vía Git
            try:
                add_tool = await git_mcp.find_tool(["add"]) or await git_mcp.find_tool(["stage"])
                commit_tool = await git_mcp.find_tool(["commit"])
                if not add_tool or not commit_tool:
                    print("✖ No encontré 'add'/'commit'. Revisa ':mcp.tools' en Git MCP."); continue
                await git_mcp.call_tool(add_tool, {"paths": ["README.md"]})
                await git_mcp.call_tool(commit_tool, {"message": "docs: add README via MCP"})
                print(f"✔ README agregado y commit realizado ('{add_tool}' + '{commit_tool}')")
            except Exception as e:
                print(f"✖ Error en add/commit: {e}"); continue

            current_mcp = git_mcp
            print("✔ Escenario Git completado. Revisa el log con ':log.tail'")
            continue

        # Conversación normal LLM
        mem.add_user(user)
        answer = llm.ask(mem.window())
        mem.add_assistant(answer)
        print("[DunkMaster]", answer)

if __name__ == "__main__":
    asyncio.run(main())
