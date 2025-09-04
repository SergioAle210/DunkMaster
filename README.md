# DunkMaster-Host — Chatbot (OpenAI) + Remote MCP

A terminal chatbot wired to the **OpenAI API** (Chat Completions) and a **remote MCP server** (Streamable HTTP).  
This repository satisfies the first deliverables: **(1)** LLM API connection, **(2)** session context, **(3)** MCP interactions logging, and **(7)** a remote MCP server. The remote MCP here exposes safe, simple tools (`ping`, `time_now`, `nba_trivia`) to validate transport and JSON‑RPC. Later you will add official local MCP servers (Filesystem/Git) and your non‑trivial local MCP stats server with CSVs.

> **Security**: Keep your API key private. Store it in `./.secrets/.venv` (or `./.secrets/.env`) and never commit it.  
> Example (already supported by the code):  
> `OPENAI_API_KEY=YOUR_KEY` and `OPENAI_MODEL=gpt-4.1-mini` in `./.secrets/.venv`.

---

## Features

- **LLM API connection (OpenAI)** — `dunkmaster/llm.py` calls Chat Completions with a basketball-expert **system instruction**.
- **Context retention** — `dunkmaster/memory.py` maintains a rolling transcript (last *k* turns) and the CLI sends it each call.
- **MCP logging** — `dunkmaster/logger.py` logs `sync/request/response` events as JSONL in `logs/mcp.jsonl`.
- **Remote MCP (Streamable HTTP)** — `remote_mcp/server.py` exposes minimal tools to verify client–server flow.
- **Hidden secrets** — both `./.secrets/.venv` and `./.secrets/.env` are loaded automatically.

---

## Requirements

- Python **3.10+**
- OpenAI API key (`OPENAI_API_KEY`)
- (Optional) Select a default model via `OPENAI_MODEL` (defaults to `gpt-4.1-mini`)

---

## Install

```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\activate
# macOS/Linux
# source .venv/bin/activate

pip install -r requirements.txt
```

Create hidden secrets:
```bash
mkdir .secrets
# Preferred: .secrets/.venv
echo OPENAI_API_KEY=YOUR_KEY      >  .secrets/.env
echo OPENAI_MODEL=gpt-4.1-mini    >> .secrets/.env
# Alternative: .secrets/.env (the app loads both)
```

---

## Run the Remote MCP server

```bash
python remote_mcp/server.py
# → serves Streamable HTTP under http://localhost:8000/mcp
```

## Run the Chatbot

```bash
python cli.py
```

### In‑chat commands

```
:help
:model <name>                 # e.g., gpt-4.1-mini
:mcp.connect <url>            # e.g., http://localhost:8000/mcp
:mcp.tools                    # list tools
:mcp.call <tool> <json-args>  # e.g., :mcp.call time_now {}
:quit
```

### MCP logs

All MCP requests/responses are appended to `logs/mcp.jsonl`. Use `type` (Windows) or `tail -f` (macOS/Linux) to inspect.

---

## Example session

```
# terminal 1
python remote_mcp/server.py
# → http://localhost:8000/mcp

# terminal 2
python cli.py
:mcp.connect http://localhost:8000/mcp
:mcp.tools
:mcp.call ping {}
:mcp.call time_now {}
:mcp.call nba_trivia {}
Who was Michael Jordan?
And what year was he born?
```

---

## Troubleshooting

- **ModuleNotFoundError: remote_mcp** — Ensure `remote_mcp/__init__.py` exists. This repo runs Uvicorn **with the ASGI app object** to avoid import‑by‑string issues (common on Windows or paths with spaces).
- **No response from MCP** — Confirm the server is running and the URL includes `/mcp` (e.g., `http://localhost:8000/mcp`).
- **Auth errors** — Verify `.secrets/.venv` has a valid `OPENAI_API_KEY`. Restart your shell after edits.
- **Port in use** — Change the `PORT` env var or stop other processes using `8000`.

---

## License

MIT (or your preferred license).
