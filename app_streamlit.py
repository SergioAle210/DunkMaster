# app_streamlit.py
# Streamlit UI for DunkMaster with OKC theme, right/left chat bubbles and persistent memory.

import os
import asyncio
import re
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from dunkmaster.llm import LLMClient
from dunkmaster.memory import Memory
from dunkmaster.orchestrator import Orchestrator
import threading, asyncio

load_dotenv(dotenv_path=Path(".") / ".secrets" / ".env")

st.set_page_config(page_title="DunkMaster — ShAI", page_icon="🏀", layout="wide")

# OKC styles + bubble layout (user -> right, bot -> left)
st.markdown("""
<style>
.block-container { max-width: 1200px; padding-top: 1rem; padding-bottom: 3rem; }
html, body, .block-container { background: #0c1117; }
h1, h2, h3, h4, h5 { color: #e2e8f0; }

/* filas */
.msg-row { display:flex; width:100%; margin: 10px 0; }
.msg-row.user { justify-content: flex-end; }
.msg-row.bot  { justify-content: flex-start; }

/* burbujas grandes */
.bubble {
  max-width: min(70vw, 740px);
  padding: 14px 16px;
  border-radius: 18px;
  color: #fff;
  font-size: 0.95rem;
  line-height: 1.5;
  box-shadow: 0 8px 24px rgba(0,0,0,.25);
  word-wrap: break-word;
  white-space: pre-wrap;
}
.bubble.user { background: #f25f2b; }  /* OKC orange */
.bubble.bot  { background: #007ac1; }  /* Thunder blue */

.name { font-size: 0.78rem; margin: 0 4px 6px 4px; color: #cbd5e1; opacity: .95; }
.wrap { display: flex; flex-direction: column; }
.streamlit-expanderHeader { font-weight: 700; }
</style>
""", unsafe_allow_html=True)

# Helpers
def _ensure_loop():
    if "loop" not in st.session_state:
        loop = asyncio.new_event_loop()
        th = threading.Thread(target=loop.run_forever, daemon=True)
        th.start()
        st.session_state.loop = loop

# Run a coroutine in the session's event loop and wait for the result
def run_coro(coro):
    _ensure_loop()
    fut = asyncio.run_coroutine_threadsafe(coro, st.session_state.loop)
    return fut.result()

# Humanize common basketball stats abbreviations
def humanize_stats(text: str) -> str:
    if not text:
        return text
    repl = [
        (r"\bppg\b", "puntos por juego"),
        (r"\bapg\b", "asistencias por juego"),
        (r"\brpg\b", "rebotes por juego"),
        (r"\btrb\b", "rebotes"),
        (r"\bast\b", "asistencias"),
        (r"\bpts\b", "puntos"),
        (r"\bortg\b", "ofensive rating"),
        (r"\bdrtg\b", "defensive rating"),
        (r"\bnrtg\b", "net rating"),
        (r"\bts%\b", "true shooting %"),
        (r"\befg%\b", "effective FG %"),
        (r"\btov%\b", "pérdidas %"),
        (r"\borb%\b", "rebotes ofensivos %"),
        (r"\bpace\b", "ritmo"),
    ]
    out = text
    for pat, repl_txt in repl:
        out = re.sub(pat, repl_txt, out, flags=re.IGNORECASE)
    return out

# Render a message bubble
def render_msg(role: str, name: str, text: str):
    side = "user" if role == "user" else "bot"
    safe = humanize_stats(text or "")
    st.markdown(
        f"""
<div class="msg-row {side}">
  <div class="wrap">
    <div class="name">{name}</div>
    <div class="bubble {'user' if side=='user' else 'bot'}">{safe}</div>
  </div>
</div>
""",
        unsafe_allow_html=True,
    )

# Session state
if "chat" not in st.session_state:
    st.session_state.chat = []  # [{role:'user'|'assistant', text:'...', results?, side?}]

# Persistent Memory in session_state
if "memory" not in st.session_state:
    st.session_state.memory = Memory()

# Seed memory once from existing chat (solo si la memoria está vacía)
if not st.session_state.memory.messages and st.session_state.chat:
    for m in st.session_state.chat:
        if m["role"] == "user":
            st.session_state.memory.add_user(m["text"])
        elif m["role"] == "assistant":
            st.session_state.memory.add_assistant(m["text"])

mem = st.session_state.memory  # alias cómodo

# Header
st.title("ShAI — DunkMaster 🏀")
st.caption("Tema OKC | Usuario: **Serch** · Bot: **ShAI**")

# Models + orchestrator
model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
llm = LLMClient(model=model)
default_repo = str(Path.cwd().resolve())
if "orch" not in st.session_state:
    st.session_state.orch = Orchestrator(default_repo=default_repo, autoclose=False)

orch = st.session_state.orch

with st.sidebar:
    st.subheader("Sesión MCP")
    if st.button("Cerrar conexiones MCP"):
        try:
            run_coro(orch.shutdown())
            st.success("Conexiones MCP cerradas.")
        except Exception as e:
            st.error(f"Error al cerrar MCP: {e}")

    st.caption("Usa este botón si notas procesos colgados o vas a reiniciar los servidores MCP.")

# Render history
for msg in st.session_state.chat:
    if msg["role"] == "user":
        render_msg("user", "Serch", msg["text"])
    else:
        render_msg("assistant", "ShAI", msg["text"])
        if msg.get("results") or msg.get("side"):
            with st.expander("Ver detalles de ejecución (MCP)", expanded=False):
                if msg.get("results"):
                    st.markdown("**Resultados:**")
                    for r in msg["results"]:
                        st.code(r)
                if msg.get("side"):
                    st.markdown("**Herramientas llamadas:**")
                    for s in msg["side"]:
                        st.write(f"- {s}")

if "_last_exec_key" not in st.session_state:
    st.session_state._last_exec_key = None

# Input
prompt = st.chat_input("Escribe tu mensaje…")
if prompt:
    exec_key = (prompt, len(st.session_state.chat))

    if st.session_state._last_exec_key == exec_key:
        st.stop()

    st.session_state._last_exec_key = exec_key

    st.session_state.chat.append({"role": "user", "text": prompt})
    mem.add_user(prompt)
    render_msg("user", "Serch", prompt)

    plan = orch.plan(prompt)

    try:
        # Execute plan if there are steps, otherwise just ask the LLM
        if plan.get("steps"):
            reply, side, results = run_coro(orch.execute(plan))
            mem.add_assistant(reply)
            st.session_state.chat.append(
                {"role": "assistant", "text": reply, "results": results, "side": side}
            )
            render_msg("assistant", "ShAI", reply)

            has_results = any(bool(r) for r in (results or []))
            has_side = any(bool(s) for s in (side or []))

            # Show details expander if there are results or side effects
            if has_results or has_side:
                with st.expander("Ver detalles de ejecución (MCP)", expanded=False):
                    if has_results:
                        st.markdown("**Resultados:**")
                        for r in results:
                            if r:
                                st.code(r)
                    if has_side:
                        st.markdown("**Herramientas llamadas:**")
                        for s in side:
                            if s:
                                st.write(f"- {s}")
        else:
            # Just ask the LLM
            answer = llm.ask(mem.window())
            mem.add_assistant(answer)

            # Append and render
            st.session_state.chat.append({"role": "assistant", "text": answer})
            render_msg("assistant", "ShAI", answer)
    except Exception as e:
        err = f"Ocurrió un error: {e}"
        mem.add_assistant(err)
        st.session_state.chat.append({"role": "assistant", "text": err})
        render_msg("assistant", "ShAI", err)

st.session_state.memory = mem
