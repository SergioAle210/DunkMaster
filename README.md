# DunkMaster — Terminal Chatbot (OpenAI) + Remote MCP (Cloud Run) + Local MCPs

A terminal chatbot wired to the **OpenAI API** and multiple **Model Context Protocol (MCP)** servers:

- **Remote MCP (HTTP, Cloud Run)** — public endpoint used from the chatbot; exposes demo tools: `echo`, `uppercase`, `word_count`.
- **Official local MCP servers** — Filesystem & Git (spawned by the chatbot over stdio).
- **Local NBA Stats MCP** — your non-trivial local server that queries 22 NBA CSVs (1947 → present).

This repository covers coursework items:  
**(1)** LLM API connection, **(2)** session context, **(3)** interaction logging, **(4)** use of official local MCPs (FS + Git) via natural language, and **(7)** a remote MCP server deployed to the cloud and integrated with the chatbot.

> **Security**: never commit secrets. Store them in `./.secrets/.env` (single file). Restart your shell after edits.

---

## Project layout

```
.
├─ .secrets/
│   └─ .env                      # environment variables (NOT tracked)
├─ demo-repo/                    # sample repo that the bot can edit/commit
├─ dunkmaster/
│   ├─ llm.py                    # OpenAI client (chat completions)
│   ├─ memory.py                 # short-term memory (session context)
│   ├─ logger.py                 # JSONL logging to logs/mcp.jsonl
│   ├─ mcp_client.py             # Local (stdio) + Remote (HTTP) MCP clients
│   └─ orchestrator.py           # planner + tool execution
├─ logs/
│   └─ mcp.jsonl                 # log of MCP sync/requests/responses
├─ remote_mcp/                   # REMOTE MCP server (FastAPI) for Cloud Run
│   ├─ __init__.py
│   ├─ Dockerfile                # Python 3.12 slim
│   ├─ requirements.txt          # fastapi, uvicorn, pydantic
│   └─ server.py                 # exposes /health, /mcp/tools, /mcp/call
├─ cli.py                        # terminal UI (Spanish), natural-language only
├─ requirements.txt              # chatbot dependencies
└─ README.md
```

---

## Prerequisites

- **Python 3.10+** (3.12 recommended)
- **OpenAI** API key
- **Node.js ≥ 18** (for the official Filesystem MCP via `npx`)
- **Git** (for Git MCP server and local repo ops)
- (For remote deploy) **Google Cloud SDK (`gcloud`)**

---

## Setup

Create & activate a virtualenv, then install deps:

```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\activate
# macOS/Linux
# source .venv/bin/activate

pip install -r requirements.txt
```

Create secrets in **`.secrets/.env`** (**no quotes**):

```bash
mkdir .secrets 2>NUL || true

# REQUIRED
echo OPENAI_API_KEY=sk-xxx                   >  .secrets/.env
echo OPENAI_MODEL=gpt-4.1-mini               >> .secrets/.env

# OPTIONAL (local stats MCP)
# echo STATS_MCP_PATH=C:/path/to/MCP-Local-DunkMaster/server.py >> .secrets/.env
# echo STATS_DATA_PATH=C:/path/to/MCP-Local-DunkMaster/data     >> .secrets/.env

# When the remote MCP is deployed:
# echo REMOTE_MCP_URL=https://<your-cloud-run-url>              >> .secrets/.env
```

Restart your shell to reload env vars.

---

## Run the chatbot

```bash
python cli.py
```

### Talk naturally (no manual commands)

Examples you can say, one per turn:

- “Crea el repositorio `demo-repo`, agrega un README con una línea y haz commit ‘docs: add README’.”
- “Agrega esta línea al README y confirma en git: _Hola Soy Sergio Orellana_.”
- “Muéstrame el contenido del README del repo `demo-repo`.”
- “Usa el **servidor remoto** para poner en mayúsculas: `Go Bulls`.”
- “Cuenta las palabras de `esta frase corta` con el MCP remoto.”
- “Dame el **resumen de Michael Jordan** usando el servidor de **estadísticas**.”

The planner maps those requests to tools: `fs.*`, `git.*`, `remote.*`, `stats.*`.  
All interactions are logged in `logs/mcp.jsonl`. You can ask: “Muéstrame las últimas 40 líneas del log MCP”.

---

## Official local MCP servers (FS + Git)

The chatbot launches them itself (stdio):

- **Filesystem MCP**: `npx @modelcontextprotocol/server-filesystem <root>`
- **Git MCP**: `python -m mcp_server_git --repository <path>`

> On Windows, ensure `node`, `npx`, and `python` are on PATH. The repo root should exist (e.g., `demo-repo/`).  
> The FS server only reads/writes **inside** its `<root>`—paths outside will be denied.

---

## Local NBA Stats MCP (non-trivial)

In your separate repo **MCP-Local-DunkMaster** you expose tools like `player_summary`, `top_scorers`, `compare_players`, `team_summary` over the 22 CSVs.

1. Install that server’s requirements and keep it accessible on disk.
2. Point the chatbot to the server and data folder in `.secrets/.env`:

```
STATS_MCP_PATH=C:/Users/.../MCP-Local-DunkMaster/server.py
STATS_DATA_PATH=C:/Users/.../MCP-Local-DunkMaster/data
```

Then ask the bot:  
“¿Qué promedio por juego tuvo Michael Jordan en 1996 usando el servidor de estadísticas?”

---

## Remote MCP (HTTP, Cloud Run)

The folder `remote_mcp/` contains a small FastAPI server:

- `GET /health` → `{"ok": true}`
- `GET /mcp/tools` → available tools (`echo`, `uppercase`, `word_count`)
- `POST /mcp/call` → run a tool

### Local test with Docker (optional)

```bash
docker build -t dunkmaster-remote-mcp -f remote_mcp/Dockerfile remote_mcp
docker run --rm -p 8000:8000 dunkmaster-remote-mcp
# Test
curl http://127.0.0.1:8000/health
```

### Deploy to Cloud Run (from PowerShell)

```powershell
gcloud auth login
gcloud config set project <YOUR_PROJECT_ID>   # e.g., red-octane-471018-i3
gcloud run deploy dunkmaster-remote-mcp --source ".\remote_mcp" --region us-central1 --allow-unauthenticated
# Get URL
$URL = gcloud run services describe dunkmaster-remote-mcp --region us-central1 --format "value(status.url)"
$URL
```

Set the URL in `.secrets/.env` of the chatbot:

```
REMOTE_MCP_URL=https://dunkmaster-remote-mcp-<...>.us-central1.run.app
```

Now you can say: “Usa el **servidor remoto** para poner en mayúsculas `Go Bulls`.”

---

## Troubleshooting

- **Project number vs Project ID** (Cloud Run): use the **Project ID** string, not the numeric project number.
- **403/401 on Cloud Run URL**: deploy with `--allow-unauthenticated` or grant `roles/run.invoker` to `allUsers`.
- **Filesystem MCP ‘Access denied’**: path must be under the configured `<root>`.
- **`npx` errors on Windows**: don’t pass flags like `--root`; use positional root: `...server-filesystem <root>`.
- **No logs**: ensure `logs/` exists and the app can write to `logs/mcp.jsonl`.
- **Stats server errors**: check `STATS_MCP_PATH`/`STATS_DATA_PATH` in `.secrets/.env` (no quotes; forward slashes help on Windows).

---

## Conventional commits (examples)

- `feat(remote): add HTTP MCP client and planner support for remote tools`
- `fix(remote-mcp): correct Dockerfile COPY context; run server via python`
- `chore(deps): add httpx for remote MCP client`

---

## License

MIT
