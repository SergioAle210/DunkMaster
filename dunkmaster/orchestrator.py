"""
orchestrator.py — Plan and execute tool calls from natural language.

- Uses OpenAI to produce a JSON plan with steps (fs.*, git.*, stats.*, remote.*).
- Manages MCP connections: filesystem/git (STDIO), stats (STDIO or JSON-RPC HTTP),
  and a remote HTTP MCP.
- Runs steps sequentially and returns (final_reply, side_log, results_texts).
"""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import json
import subprocess
from typing import Any, Dict, List, Optional, Tuple
import os
import re


from openai import OpenAI
from dunkmaster.mcp_client import LocalMCP, RemoteMCP, JsonRpcMCP
from dunkmaster.llm import LLMClient, SUMMARIZER_SYSTEM

# System prompt for the planner: always return a strict JSON plan.
ROUTER_SYSTEM = """
You are an action planner for a developer assistant that can call these MCP servers:
- filesystem MCP (root = repo_path) for reading/writing files
- git MCP (repository = repo_path) for staging/committing/log/status
- stats MCP (local NBA CSV analytics)
- remote MCP (HTTP in the cloud) with tools: echo, uppercase, word_count

Convert the user's natural-language request (Spanish or English) into a STRICT JSON plan.
Always return only a JSON object; no extra text. Schema:
{
  "repo_path": "<optional absolute or relative path; omit to keep current>",
  "steps": [
    {"tool":"fs.write","path":"README.md","mode":"append|overwrite","content":"..."},
    {"tool":"fs.read","path":"README.md"},
    {"tool":"git.init"},
    {"tool":"git.add","files":["README.md"]},
    {"tool":"git.commit","message":"docs: update README"},
    {"tool":"git.status"},
    {"tool":"git.log","max_count":5},
    {"tool":"log.tail","lines":20},
    {"tool":"stats.player_summary","player":"Michael Jordan","as":"mj"},
    {"tool":"stats.team_summary","season":1996,"team":"Chicago Bulls","as":"team96"},
    {"tool":"remote.uppercase","text":"Go Bulls","as":"shout"},
    {"tool":"llm.generate","prompt":"Resume the Chicago Bulls 1996 season in 6 lines (Spanish).","as":"bulls96"}
  ],
  "final_reply": "one-paragraph friendly response to the user (Spanish)."
}

Rules:
- If the user says 'add a line to README', use fs.write with mode='append'.
- Commit ONLY if the user asks to commit (e.g., 'haz commit', 'guárdalo en git'). Otherwise skip commit.
- When a repo is mentioned, set repo_path; else leave it empty to keep current.
- Prefer short, specific plans (1–4 steps). Avoid extra work.
- If the request is informational only, return steps: [].
- Use "as" to ALIAS the textual output of a step. Later, reference it with {{alias}} in fs.write content.
- You may also use {{last_output}} to insert the most recent step's text output.
- If the user asks for narrative/summary/text not tied to a specific stats/remote tool, add a step {"tool":"llm.generate","prompt":"...","as":"..."} and then write it with fs.write using {{that_alias}}.

Example (save a generated summary):
{
  "repo_path":"demo-repo",
  "steps":[
    {"tool":"llm.generate","prompt":"Resume la carrera de Michael Jordan en 6 líneas (markdown)","as":"mj"},
    {"tool":"fs.write","path":"README.md","mode":"append","content":"## Resumen MJ\\n\\n{{mj}}"}
  ],
  "final_reply":"Listo, dejé el resumen en README.md."
}

- After any stats.* step, if the user asked to “explain”, “resume”, “in simple words” o similar, add:
{"tool":"llm.generate","prompt":"Explain the following information in simple language for someone new to basketball. Translate the acronyms. Text to explain:\n\n{{last_output}}","as":"exp"}
and then write it with fs.write using {{exp}}.

When adding llm.generate, always include "as": "<alias>", then use {{alias}} in fs.write
"""


@dataclass
class OrchestratorState:
    current_repo: Optional[str] = None  # absolute path
    fs: Optional[LocalMCP] = None
    git: Optional[LocalMCP] = None
    stats: Optional[LocalMCP] = None
    remote: Optional[RemoteMCP] = None



class Orchestrator:
    """Plans with OpenAI and executes steps against MCP servers."""
    def __init__(self, default_repo: Optional[str] = None, autoclose: bool = True):
        self.client = OpenAI()
        self.state = OrchestratorState(current_repo=default_repo)
        self.text_llm = LLMClient(model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"))
        self.autoclose = autoclose

    # Planning

    # Get the model for the router (default gpt-4.1-mini)
    def _router_model(self) -> str:
        return os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

    # Parse JSON with tolerance to wrappers
    def _parse_json(self, text: str) -> Dict[str, Any]:
        """Be tolerant to wrappers; try to extract the first JSON object."""
        try:
            return json.loads(text)
        except Exception:
            start, end = text.find("{"), text.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(text[start:end + 1])
                except Exception:
                    pass
        return {"steps": [], "final_reply": None}

    # Generate a plan from user text
    def plan(self, user_text: str) -> Dict[str, Any]:
        msgs = [{"role": "system", "content": ROUTER_SYSTEM},
                {"role": "user", "content": user_text}]
        resp = self.client.chat.completions.create(
            model=self._router_model(),
            messages=msgs,
            temperature=0.0,
        )
        text = resp.choices[0].message.content or "{}"
        plan = self._parse_json(text)
        if "steps" not in plan:
            plan["steps"] = []
        return plan

    # Helpers

    # Resolve the repo path (absolute) and update current_repo if provided
    def _resolve_repo(self, plan_repo: Optional[str]) -> str:
        """Return absolute repo path and update current_repo if provided."""
        base = Path(plan_repo).expanduser().resolve() if plan_repo else None
        if base is None:
            return str(Path(self.state.current_repo or Path.cwd()).resolve())
        self.state.current_repo = str(base)
        return str(base)

    # Normalize a path to be under the repo folder
    def _abs_in_repo(self, repo_abs: str, path: str) -> str:
        """Normalize a file path to live under the selected repo folder."""
        p = Path(path)
        if p.is_absolute():
            try:
                p.relative_to(repo_abs)
                return str(p)
            except Exception:
                return str(Path(repo_abs) / p.name)
        return str(Path(repo_abs) / p)

    # Ensure local folder exists and connect filesystem MCP
    async def _ensure_fs(self, repo_abs: str) -> LocalMCP:
        Path(repo_abs).mkdir(parents=True, exist_ok=True)
        if self.state.fs and self.state.fs.connected:
            return self.state.fs
        fs = LocalMCP.filesystem(repo_abs)
        await fs.connect()
        self.state.fs = fs
        return fs

    # Ensure the local folder is a git repo (git init if needed)
    def _ensure_local_git_repo(self, repo_abs: str):
        if not (Path(repo_abs) / ".git").exists():
            subprocess.run(["git", "init", repo_abs], check=True)

    # Git MCP via STDIO
    async def _ensure_git(self, repo_abs: str) -> LocalMCP:
        Path(repo_abs).mkdir(parents=True, exist_ok=True)
        self._ensure_local_git_repo(repo_abs)
        if self.state.git and self.state.git.connected:
            return self.state.git
        git = LocalMCP.git(repo_abs)
        await git.connect()
        self.state.git = git
        return git

    async def _ensure_stats(self) -> LocalMCP | JsonRpcMCP:
        """Prefer HTTP JSON-RPC (STATS_MCP_URL), else spawn via STDIO."""
        if self.state.stats and self.state.stats.connected:
            return self.state.stats
        url = os.getenv("STATS_MCP_URL")
        if url:
            stats = JsonRpcMCP(url, server_name="stats-jsonrpc")
            await stats.connect()
            self.state.stats = stats  # type: ignore[assignment]
            return stats
        sp, dp = os.getenv("STATS_MCP_PATH"), os.getenv("STATS_DATA_PATH")
        if not sp or not dp:
            raise RuntimeError("Set STATS_MCP_URL or STATS_MCP_PATH/STATS_DATA_PATH in .secrets/.env")
        stats = LocalMCP.stats(sp, dp)
        await stats.connect()
        self.state.stats = stats
        return stats

    async def _ensure_remote(self) -> RemoteMCP:
        """Connect remote HTTP MCP using REMOTE_MCP_URL."""
        if self.state.remote and self.state.remote.connected:
            return self.state.remote
        url = os.getenv("REMOTE_MCP_URL")
        if not url:
            raise RuntimeError("Set REMOTE_MCP_URL in ./.secrets/.env (no quotes).")
        remote = RemoteMCP(url)
        await remote.connect()
        self.state.remote = remote
        return remote

    @staticmethod
    def _extract_local_text(resp) -> str:
        """Extract text from SDK pydantic responses (resp.content[0].text)."""
        if getattr(resp, "content", None):
            blk = resp.content[0]
            return getattr(blk, "text", "") or str(blk)
        return ""

    @staticmethod
    def _extract_any_text(resp) -> str:
        """Extract text from either SDK response or JSON-RPC dict."""
        if hasattr(resp, "content"):
            try:
                blk = resp.content[0]
                return getattr(blk, "text", "") or str(blk)
            except Exception:
                pass
        if isinstance(resp, dict):
            try:
                items = resp.get("content", [])
                if items and isinstance(items, list):
                    return str(items[0].get("text", ""))
            except Exception:
                pass
        return ""

    @staticmethod
    def _extract_remote_text(resp_dict: Dict[str, Any]) -> str:
        """Extract {'content':[{'type':'text','text':...}]} → 'text'."""
        try:
            items = resp_dict.get("content", [])
            if items and isinstance(items, list):
                return str(items[0].get("text", ""))
        except Exception:
            pass
        return ""

    def _coerce_steps(self, steps_raw: Any) -> List[Dict[str, Any]]:
        """
        Make 'steps' robust:
        - If it's a JSON string, try json.loads.
        - If it's a dict of numbered keys, convert to list ordered by key.
        - If it's already a list, keep only dict elements.
        - Else return [].
        """
        try:
            if isinstance(steps_raw, str):
                # e.g. steps: "[{...},{...}]"
                loaded = json.loads(steps_raw)
                steps_raw = loaded
        except Exception:
            return []

        if isinstance(steps_raw, dict):
            # e.g. {"0": {...}, "1": {...}}
            try:
                # order by numeric key if possible
                items = sorted(steps_raw.items(), key=lambda kv: int(kv[0]))
            except Exception:
                items = list(steps_raw.items())
            return [v for _, v in items if isinstance(v, dict)]

        if isinstance(steps_raw, list):
            return [x for x in steps_raw if isinstance(x, dict)]

        return []

    def _normalize_plan(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        """Ensure plan has the expected shape."""
        plan = dict(plan or {})
        plan["steps"] = self._coerce_steps(plan.get("steps", []))
        if "final_reply" not in plan or not isinstance(plan["final_reply"], str):
            plan["final_reply"] = None
        return plan

    # Templating helpers

    def _render_template(self, template: str, aliases: Dict[str, str], last_output: Optional[str]) -> str:
        """Replace {{alias}} and {{last_output}} in strings."""
        pattern = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")
        def repl(m):
            key = m.group(1)
            if key == "last_output":
                return last_output or ""
            return aliases.get(key, "")
        return pattern.sub(repl, template)
    
    @staticmethod
    # Detect if text looks like an error message (case-insensitive)
    def _looks_like_error(txt: str) -> bool:
        if not txt:
            return False
        t = txt.strip().lower()
        return (
            t.startswith("error:") or
            "enoent" in t or
            "no such file or directory" in t
        )
    
    @staticmethod
    # Normalize text blocks for comparison (case-insensitive, ignore whitespace differences)
    def _normalize_block(s: str) -> str:
        if not s:
            return ""
        s = s.replace("\r\n", "\n")
        lines = [ln.rstrip() for ln in s.splitlines()]
        out = "\n".join(lines).strip()
        while "\n\n\n" in out:
            out = out.replace("\n\n\n", "\n\n")
        return out.lower()

    # File/Git ops

    async def _fs_write(self, fs: LocalMCP, repo_abs: str, path: str, content: str, mode: str = "overwrite"):
        # Use for both 'append' and 'overwrite' modes
        write_tool = (
            await fs.find_tool(["write_file"])
            or await fs.find_tool(["write", "file"])
            or await fs.find_tool(["write"])
        )
        if not write_tool:
            raise RuntimeError("Filesystem MCP has no 'write' tool")

        abs_path = self._abs_in_repo(repo_abs, path)

        current = ""
        # Try to read current content (if any) to avoid duplicate appends or identical overwrites
        read_tool = (
            await fs.find_tool(["read_file"])
            or await fs.find_tool(["read", "file"])
            or await fs.find_tool(["read"])
        )
        if read_tool:
            try:
                # Read current content (if any)
                cur = await fs.call_tool(read_tool, {"path": abs_path})
                # If read yields an error-looking text, treat as empty
                maybe = self._extract_local_text(cur) or ""
                # If read yields an error-looking text, treat as empty
                current = "" if self._looks_like_error(maybe) else maybe
            except Exception:
                current = ""

        # Normalize both current and new content for comparison
        norm_current = self._normalize_block(current)
        norm_new     = self._normalize_block(content or "")

        # Handle modes
        if mode == "append":
            # Skip if new content is already present (case-insensitive, ignoring whitespace)
            if norm_new and norm_new in norm_current:
                return {"skipped": True, "reason": "duplicate_append_block"}
            
            # Ensure there's a newline before appending (if current doesn't end with one)
            if current and not current.endswith("\n"):
                current += "\n"
            content_to_write = current + (content or "")
            return await fs.call_tool(write_tool, {"path": abs_path, "content": content_to_write})

        # mode == "overwrite"
        if norm_current == norm_new:
            return {"skipped": True, "reason": "identical_overwrite"}

        return await fs.call_tool(write_tool, {"path": abs_path, "content": content or ""})

    # Git ops
    async def _git_init(self, git: LocalMCP, repo_abs: str):
        init_tool = await git.find_tool(["git_init"]) or await git.find_tool(["init"])
        if init_tool:
            return await git.call_tool(init_tool, {"repo_path": repo_abs})
        return None

    # Git add
    async def _git_add(self, git: LocalMCP, repo_abs: str, files: List[str]):
        add_tool = await git.find_tool(["git_add"]) or await git.find_tool(["add"])
        if not add_tool:
            raise RuntimeError("Git MCP has no 'git_add' tool")
        return await git.call_tool(add_tool, {"repo_path": repo_abs, "files": files})

    # Git commit
    async def _git_commit(self, git: LocalMCP, repo_abs: str, message: str):
        commit_tool = await git.find_tool(["git_commit"]) or await git.find_tool(["commit"])
        if not commit_tool:
            raise RuntimeError("Git MCP has no 'git_commit' tool")
        return await git.call_tool(commit_tool, {"repo_path": repo_abs, "message": message})

    # Git status
    async def _git_status(self, git: LocalMCP, repo_abs: str):
        status_tool = await git.find_tool(["git_status"]) or await git.find_tool(["status"])
        if status_tool:
            return await git.call_tool(status_tool, {"repo_path": repo_abs})
        return None

    # Git log
    async def _git_log(self, git: LocalMCP, repo_abs: str, max_count: int = 5):
        log_tool = await git.find_tool(["git_log"]) or await git.find_tool(["log"])
        if log_tool:
            return await git.call_tool(log_tool, {"repo_path": repo_abs, "max_count": int(max_count)})
        return None

    async def shutdown(self):
        """Close all MCP connections."""
        try:
            if self.state.fs and hasattr(self.state.fs, "close"):
                await self.state.fs.close()
        except Exception:
            pass
        try:
            if self.state.git and hasattr(self.state.git, "close"):
                await self.state.git.close()
        except Exception:
            pass
        try:
            if self.state.stats and hasattr(self.state.stats, "close"):
                await self.state.stats.close()
        except Exception:
            pass
        try:
            if self.state.remote and hasattr(self.state.remote, "disconnect"):
                await self.state.remote.disconnect()
        except Exception:
            pass
        self.state.fs = self.state.git = self.state.stats = self.state.remote = None

    # Execute a plan with steps, returning (final_reply, side_log, results_texts).
    async def execute(self, plan: Dict[str, Any]) -> Tuple[str, List[str], List[str]]:
        # Normalize plan and ensure MCPs
        plan = self._normalize_plan(plan)
        repo_abs = self._resolve_repo(plan.get("repo_path"))
        steps = plan.get("steps", [])
        side: List[str] = []
        results: List[str] = []

        # Determine needed MCPs
        need_fs   = any(s.get("tool", "").startswith("fs.") for s in steps)
        need_git  = any(s.get("tool", "").startswith("git.") for s in steps)
        need_stats = any(s.get("tool", "").startswith("stats.") for s in steps)
        need_remote = any(s.get("tool", "").startswith("remote.") for s in steps)

        fs = git = stats = remote = None

        aliases: Dict[str, str] = {}
        last_output: Optional[str] = None

        # Execute steps sequentially
        try:
            fs     = await self._ensure_fs(repo_abs)   if need_fs else None
            git    = await self._ensure_git(repo_abs)  if need_git else None
            stats  = await self._ensure_stats()        if need_stats else None
            remote = await self._ensure_remote()       if need_remote else None

            for s in steps:
                # Each step is a dict with a "tool" key
                if not isinstance(s, dict):
                    side.append(f"(ignored malformed step: {s!r})")
                    continue

                t = s.get("tool", "") or ""

                # Filesystem steps
                if t == "fs.write":
                    path, mode, content = s.get("path", ""), s.get("mode", "overwrite"), s.get("content", "")
                    # Render placeholders antes de escribir
                    content = self._render_template(content, aliases, last_output)
                    await self._fs_write(fs, repo_abs, path, content, mode=mode)  # type: ignore[arg-type]
                    side.append(f"fs.write → {path}")
                    # Si este paso tiene alias, guarda exactamente lo que se escribió
                    as_alias = s.get("as")
                    if as_alias:
                        aliases[as_alias] = content
                        last_output = content
                    continue

                if t == "fs.read":
                    path = s.get("path", "")
                    read_tool = await fs.find_tool(["read_file"]) or await fs.find_tool(["read", "file"]) or await fs.find_tool(["read"])  # type: ignore[union-attr]
                    if not read_tool:
                        raise RuntimeError("Filesystem MCP has no 'read' tool")
                    abs_path = self._abs_in_repo(repo_abs, path)
                    resp = await fs.call_tool(read_tool, {"path": abs_path})  # type: ignore[union-attr]
                    raw = self._extract_local_text(resp)
                    results.append(f"Contenido de {path}:\n{raw}")
                    side.append(f"fs.read → {path}")
                    as_alias = s.get("as")
                    if as_alias:
                        aliases[as_alias] = raw
                    last_output = raw
                    continue
                
                # Git steps
                if t == "git.init":
                    await self._git_init(git, repo_abs)  # type: ignore[arg-type]
                    side.append("git.init")
                    continue

                if t == "git.add":
                    files = s.get("files", [])
                    await self._git_add(git, repo_abs, files)  # type: ignore[arg-type]
                    side.append(f"git.add → {', '.join(files)}")
                    continue

                if t == "git.commit":
                    msg = s.get("message", "update via MCP")
                    await self._git_commit(git, repo_abs, msg)  # type: ignore[arg-type]
                    side.append(f"git.commit → '{msg}'")
                    continue

                if t == "git.status":
                    resp = await self._git_status(git, repo_abs)  # type: ignore[arg-type]
                    if resp:
                        results.append(f"git status:\n{self._extract_local_text(resp)}")
                    side.append("git.status")
                    continue

                if t == "git.log":
                    n = int(s.get("max_count", 5))
                    resp = await self._git_log(git, repo_abs, max_count=n)  # type: ignore[arg-type]
                    if resp:
                        results.append(f"git log (últimos {n}):\n{self._extract_local_text(resp)}")
                    side.append(f"git.log → {n}")
                    continue

                # Log tail (local MCP logs/mcp.jsonl)
                if t == "log.tail":
                    p = Path("logs/mcp.jsonl")
                    if p.exists():
                        tail = p.read_text(encoding="utf-8").strip().splitlines()[-int(s.get("lines", 20)) :]
                        results.append("Últimas líneas del log MCP:\n" + "\n".join(tail))
                    else:
                        results.append("Log MCP vacío.")
                    side.append("log.tail")
                    continue

                # Free-form LLM generation step
                if t == "llm.generate":
                    raw_prompt = s.get("prompt","")
                    prompt = self._render_template(raw_prompt, aliases, last_output)
                    text = self.text_llm.generate(prompt, system=SUMMARIZER_SYSTEM)
                    if s.get("as"):
                        aliases[s["as"]] = text
                    last_output = text
                    results.append(text)
                    side.append("llm.generate")
                    continue

                # Stats (local MCP)
                if t == "stats.player_summary":
                    name = (await stats.find_tool(["player_summary"])) or "player_summary"  # type: ignore[union-attr]
                    resp = await stats.call_tool(name, {"player": s.get("player", "")})     # type: ignore[union-attr]
                    txt = self._extract_any_text(resp) or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp))
                    results.append(txt)
                    side.append("stats.player_summary")
                    as_alias = s.get("as")
                    if as_alias:
                        aliases[as_alias] = txt
                    last_output = txt
                    continue

                if t == "stats.top_scorers":
                    name = (await stats.find_tool(["top_scorers"])) or "top_scorers"  # type: ignore[union-attr]
                    resp = await stats.call_tool(name, {
                        "season": int(s.get("season", 0)),
                        "n": int(s.get("n", 10))
                    })  # type: ignore[union-attr]
                    txt = self._extract_any_text(resp) or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp))
                    results.append(txt)
                    side.append(f"stats.top_scorers → {s.get('season')}")
                    as_alias = s.get("as")
                    if as_alias:
                        aliases[as_alias] = txt
                    last_output = txt
                    continue

                if t == "stats.compare_players":
                    name = (await stats.find_tool(["compare_players"])) or "compare_players"  # type: ignore[union-attr]
                    resp = await stats.call_tool(name, {
                        "player_a": s.get("player_a", ""),
                        "player_b": s.get("player_b", ""),
                        "basis": s.get("basis", "per_game"),
                    })  # type: ignore[union-attr]
                    txt = self._extract_any_text(resp) or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp))
                    results.append(txt)
                    side.append("stats.compare_players")
                    as_alias = s.get("as")
                    if as_alias:
                        aliases[as_alias] = txt
                    last_output = txt
                    continue

                if t == "stats.team_summary":
                    name = (await stats.find_tool(["team_summary"])) or "team_summary"  # type: ignore[union-attr]
                    resp = await stats.call_tool(name, {
                        "season": int(s.get("season", 0)),
                        "team": s.get("team", "")
                    })  # type: ignore[union-attr]
                    txt = self._extract_any_text(resp) or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp))
                    results.append(txt)
                    side.append("stats.team_summary")
                    as_alias = s.get("as")
                    if as_alias:
                        aliases[as_alias] = txt
                    last_output = txt
                    continue

                # Remote (HTTP MCP in Cloud Run)
                if t == "remote.echo":
                    name = (await remote.find_tool(["echo"])) or "echo"  # type: ignore[union-attr]
                    resp = await remote.call_tool(name, {"text": s.get("text", "")})  # type: ignore[union-attr]
                    txt = self._extract_any_text(resp)
                    results.append(txt)
                    side.append("remote.echo")
                    as_alias = s.get("as")
                    if as_alias:
                        aliases[as_alias] = txt
                    last_output = txt
                    continue

                if t == "remote.uppercase":
                    name = (await remote.find_tool(["uppercase"])) or "uppercase"  # type: ignore[union-attr]
                    resp = await remote.call_tool(name, {"text": s.get("text", "")})  # type: ignore[union-attr]
                    txt = self._extract_any_text(resp)
                    results.append(txt)
                    side.append("remote.uppercase")
                    as_alias = s.get("as")
                    if as_alias:
                        aliases[as_alias] = txt
                    last_output = txt
                    continue

                if t == "remote.word_count":
                    name = (await remote.find_tool(["word_count"])) or "word_count"  # type: ignore[union-attr]
                    resp = await remote.call_tool(name, {"text": s.get("text", "")})  # type: ignore[union-attr]
                    txt = self._extract_any_text(resp)
                    results.append("word_count=" + txt if txt else "word_count=?")
                    side.append("remote.word_count")
                    as_alias = s.get("as")
                    if as_alias and txt is not None:
                        aliases[as_alias] = txt
                    last_output = txt
                    continue

                side.append(f"(ignored unknown tool: {t})")

            reply = plan.get("final_reply") or "Listo. He ejecutado las acciones solicitadas."
            return reply, side, results
        
        # Cleanup
        finally:
            if self.autoclose:
                try:
                    if fs and hasattr(fs, "close"):
                        await fs.close()
                except Exception:
                    pass
                try:
                    if git and hasattr(git, "close"):
                        await git.close()
                except Exception:
                    pass
                try:
                    if stats and hasattr(stats, "close"):
                        await stats.close()
                except Exception:
                    pass
                try:
                    if remote and hasattr(remote, "disconnect"):
                        await remote.disconnect()
                except Exception:
                    pass
                self.state.fs = self.state.git = self.state.stats = self.state.remote = None