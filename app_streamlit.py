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

# --- env ---
load_dotenv(dotenv_path=Path(".") / ".secrets" / ".env")

# --- page config ---
st.set_page_config(page_title="DunkMaster — ShAI", page_icon="🏀", layout="wide")

# --- OKC styles + bubble layout (user -> right, bot -> left) ---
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

# --- helpers ---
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

# --- session state ---
if "chat" not in st.session_state:
    st.session_state.chat = []  # [{role:'user'|'assistant', text:'...', results?, side?}]

# NEW: persistent Memory in session_state
if "memory" not in st.session_state:
    st.session_state.memory = Memory()

# NEW: seed memory once from existing chat (solo si la memoria está vacía)
if not st.session_state.memory.messages and st.session_state.chat:
    for m in st.session_state.chat:
        if m["role"] == "user":
            st.session_state.memory.add_user(m["text"])
        elif m["role"] == "assistant":
            st.session_state.memory.add_assistant(m["text"])

mem = st.session_state.memory  # alias cómodo

# --- header ---
st.title("ShAI — DunkMaster 🏀")
st.caption("Tema OKC | Usuario: **Serch** · Bot: **ShAI**")

# --- models + orchestrator ---
model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
llm = LLMClient(model=model)
default_repo = str(Path.cwd().resolve())
orch = Orchestrator(default_repo=default_repo)

# --- render history ---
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

# --- input ---
prompt = st.chat_input("Escribe tu mensaje…")
if prompt:
    # pinta tu mensaje (derecha) y guarda en memoria persistente
    st.session_state.chat.append({"role": "user", "text": prompt})
    mem.add_user(prompt)
    render_msg("user", "Serch", prompt)

    plan = orch.plan(prompt)

    try:
        if plan.get("steps"):
            reply, side, results = asyncio.run(orch.execute(plan))
            mem.add_assistant(reply)  # <- guarda la respuesta en memoria
            st.session_state.chat.append(
                {"role": "assistant", "text": reply, "results": results, "side": side}
            )
            render_msg("assistant", "ShAI", reply)
            if results or side:
                with st.expander("Ver detalles de ejecución (MCP)", expanded=False):
                    if results:
                        st.markdown("**Resultados:**")
                        for r in results:
                            st.code(r)
                    if side:
                        st.markdown("**Herramientas llamadas:**")
                        for s in side:
                            st.write(f"- {s}")
        else:
            # chat puro con contexto
            answer = llm.ask(mem.window())
            mem.add_assistant(answer)
            st.session_state.chat.append({"role": "assistant", "text": answer})
            render_msg("assistant", "ShAI", answer)
    except Exception as e:
        err = f"Ocurrió un error: {e}"
        mem.add_assistant(err)
        st.session_state.chat.append({"role": "assistant", "text": err})
        render_msg("assistant", "ShAI", err)

# NEW: re-asignar (por claridad; Streamlit guarda el objeto por referencia)
st.session_state.memory = mem
