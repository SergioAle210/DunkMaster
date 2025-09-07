from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import json
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from openai import OpenAI
from dunkmaster.mcp_client import LocalMCP
import os

ROUTER_SYSTEM = (
    "You are an action planner for a developer assistant that can call two MCP servers:\n"
    "- filesystem MCP (root = repo_path) for reading/writing files\n"
    "- git MCP (repository = repo_path) for staging/committing/log/status\n\n"
    "Your job: convert the user's natural-language request (Spanish or English) into a STRICT JSON plan.\n"
    "Always return a JSON object, no extra text. Schema:\n"
    "{\n"
    '  "repo_path": "<optional absolute or relative path; omit to keep current>",\n'
    '  "steps": [\n'
    '    {"tool":"fs.write","path":"README.md","mode":"append|overwrite","content":"..."},\n'
    '    {"tool":"fs.read","path":"README.md"},\n'
    '    {"tool":"git.init"},\n'
    '    {"tool":"git.add","files":["README.md"]},\n'
    '    {"tool":"git.commit","message":"docs: update README"},\n'
    '    {"tool":"git.status"},\n'
    '    {"tool":"git.log","max_count":5},\n'
    '    {"tool":"log.tail","lines":20}\n'
    "  ],\n"
    '  "final_reply": "one-paragraph friendly response to the user (Spanish)."\n'
    "}\n\n"
    "Rules:\n"
    "- If user says 'add a line to README', use fs.write with mode='append'.\n"
    "- Commit ONLY if user asks to commit (e.g., 'haz commit', 'guárdalo en git'). Otherwise skip commit.\n"
    "- When repo is mentioned, set repo_path; else leave it empty to keep current.\n"
    "- Prefer short, specific plans (1–4 steps). Avoid extra work.\n"
    "- If the request is purely informational (no file/git/log action), return steps: [].\n"
    "Extra tools for NBA stats:\n"
    '  {"tool":"stats.player_summary","player":"Michael Jordan"}\n'
    '  {"tool":"stats.top_scorers","season":1996,"n":10}\n'
    '  {"tool":"stats.compare_players","player_a":"Michael Jordan","player_b":"LeBron James","basis":"per_36"}\n'
    '  {"tool":"stats.team_summary","season":1996,"team":"Chicago Bulls"}\n'
)

@dataclass
class OrchestratorState:
    current_repo: Optional[str] = None  # absolute path
    fs: Optional[LocalMCP] = None
    git: Optional[LocalMCP] = None
    stats: Optional[LocalMCP] = None

class Orchestrator:
    def __init__(self, default_repo: Optional[str] = None):
        self.client = OpenAI()
        self.state = OrchestratorState(current_repo=default_repo)

    def _parse_json(self, text: str) -> Dict[str, Any]:
        try:
            return json.loads(text)
        except Exception:
            start = text.find("{"); end = text.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(text[start:end+1])
                except Exception:
                    pass
        return {"steps": [], "final_reply": None}

    def plan(self, user_text: str) -> Dict[str, Any]:
        msgs = [
            {"role": "system", "content": ROUTER_SYSTEM},
            {"role": "user", "content": user_text},
        ]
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

    def _router_model(self) -> str:
        return "gpt-4.1-mini"

    # ---------- helpers ----------

    def _resolve_repo(self, plan_repo: Optional[str]) -> str:
        base = Path(plan_repo).expanduser().resolve() if plan_repo else None
        if base is None:
            return str(Path(self.state.current_repo or Path.cwd()).resolve())
        self.state.current_repo = str(base)
        return str(base)

    def _abs_in_repo(self, repo_abs: str, path: str) -> str:
        p = Path(path)
        if p.is_absolute():
            try:
                p.relative_to(repo_abs)
                return str(p)
            except Exception:
                return str(Path(repo_abs) / p.name)
        return str(Path(repo_abs) / p)

    async def _ensure_fs(self, repo_abs: str) -> LocalMCP:
        Path(repo_abs).mkdir(parents=True, exist_ok=True)
        if self.state.fs and self.state.fs.connected:
            return self.state.fs
        fs = LocalMCP.filesystem(repo_abs)
        await fs.connect()
        self.state.fs = fs
        return fs

    def _ensure_local_git_repo(self, repo_abs: str):
        if not (Path(repo_abs) / ".git").exists():
            subprocess.run(["git", "init", repo_abs], check=True)

    async def _ensure_git(self, repo_abs: str) -> LocalMCP:
        Path(repo_abs).mkdir(parents=True, exist_ok=True)
        self._ensure_local_git_repo(repo_abs)
        if self.state.git and self.state.git.connected:
            return self.state.git
        git = LocalMCP.git(repo_abs)
        await git.connect()
        self.state.git = git
        return git

    async def _ensure_stats(self) -> LocalMCP:
        if self.state.stats and self.state.stats.connected:
            return self.state.stats
        sp = os.getenv("STATS_MCP_PATH")  # e.g. ..\dunkmaster-stats-mcp\server.py
        dp = os.getenv("STATS_DATA_PATH") # e.g. ..\dunkmaster-stats-mcp\data
        if not sp or not dp:
            raise RuntimeError("Set STATS_MCP_PATH and STATS_DATA_PATH environment variables.")
        stats = LocalMCP.stats(sp, dp)
        await stats.connect()
        self.state.stats = stats
        return stats

    def _extract_text(self, resp) -> str:
        if getattr(resp, "content", None):
            blk = resp.content[0]
            return getattr(blk, "text", "") or str(blk)
        return ""

    # ---------- file/git ops ----------

    async def _fs_write(self, fs: LocalMCP, repo_abs: str, path: str, content: str, mode: str = "overwrite"):
        write_tool = await fs.find_tool(["write_file"]) or await fs.find_tool(["write","file"]) or await fs.find_tool(["write"])
        if not write_tool:
            raise RuntimeError("Filesystem MCP has no 'write' tool")
        abs_path = self._abs_in_repo(repo_abs, path)
        if mode == "append":
            try:
                read_tool = await fs.find_tool(["read_file"]) or await fs.find_tool(["read","file"]) or await fs.find_tool(["read"])
                if read_tool:
                    cur = await fs.call_tool(read_tool, {"path": abs_path})
                    current = self._extract_text(cur)
                    if current and not current.endswith("\n"):
                        current += "\n"
                    content = current + content
            except Exception:
                pass
        return await fs.call_tool(write_tool, {"path": abs_path, "content": content})

    async def _git_init(self, git: LocalMCP, repo_abs: str):
        init_tool = await git.find_tool(["git_init"]) or await git.find_tool(["init"])
        if init_tool:
            return await git.call_tool(init_tool, {"repo_path": repo_abs})
        return None

    async def _git_add(self, git: LocalMCP, repo_abs: str, files: List[str]):
        add_tool = await git.find_tool(["git_add"]) or await git.find_tool(["add"])
        if not add_tool:
            raise RuntimeError("Git MCP has no 'git_add' tool")
        return await git.call_tool(add_tool, {"repo_path": repo_abs, "files": files})

    async def _git_commit(self, git: LocalMCP, repo_abs: str, message: str):
        commit_tool = await git.find_tool(["git_commit"]) or await git.find_tool(["commit"])
        if not commit_tool:
            raise RuntimeError("Git MCP has no 'git_commit' tool")
        return await git.call_tool(commit_tool, {"repo_path": repo_abs, "message": message})

    async def _git_status(self, git: LocalMCP, repo_abs: str):
        status_tool = await git.find_tool(["git_status"]) or await git.find_tool(["status"])
        if status_tool:
            return await git.call_tool(status_tool, {"repo_path": repo_abs})
        return None

    async def _git_log(self, git: LocalMCP, repo_abs: str, max_count: int = 5):
        log_tool = await git.find_tool(["git_log"]) or await git.find_tool(["log"])
        if log_tool:
            return await git.call_tool(log_tool, {"repo_path": repo_abs, "max_count": int(max_count)})
        return None

    # ---------- execute plan ----------

    async def execute(self, plan: Dict[str, Any]) -> Tuple[str, List[str], List[str]]:
        repo_abs = self._resolve_repo(plan.get("repo_path"))
        steps = plan.get("steps", [])
        side: List[str] = []
        results: List[str] = []

        need_fs = any(s.get("tool","").startswith("fs.") for s in steps)
        need_git = any(s.get("tool","").startswith("git.") for s in steps)
        need_stats= any(s.get("tool","").startswith("stats.") for s in steps)
        fs = await self._ensure_fs(repo_abs) if need_fs else None
        git = await self._ensure_git(repo_abs) if need_git else None
        stats= await self._ensure_stats()       if need_stats else None

        for s in steps:
            tool = s.get("tool","")
            if tool == "fs.write":
                path = s.get("path",""); mode = s.get("mode","overwrite")
                content = s.get("content","")
                await self._fs_write(fs, repo_abs, path, content, mode=mode)
                side.append(f"fs.write → {path}")

            elif tool == "fs.read":
                path = s.get("path","")
                read_tool = await fs.find_tool(["read_file"]) or await fs.find_tool(["read","file"]) or await fs.find_tool(["read"])
                if not read_tool:
                    raise RuntimeError("Filesystem MCP has no 'read' tool")
                abs_path = self._abs_in_repo(repo_abs, path)
                resp = await fs.call_tool(read_tool, {"path": abs_path})
                text = self._extract_text(resp)
                results.append(f"Contenido de {path}:\n{text}")
                side.append(f"fs.read → {path}")

            elif tool == "git.init":
                await self._git_init(git, repo_abs)
                side.append("git.init")

            elif tool == "git.add":
                files = s.get("files", [])
                await self._git_add(git, repo_abs, files)
                side.append(f"git.add → {', '.join(files)}")

            elif tool == "git.commit":
                message = s.get("message","update via MCP")
                await self._git_commit(git, repo_abs, message)
                side.append(f"git.commit → '{message}'")

            elif tool == "git.status":
                resp = await self._git_status(git, repo_abs)
                if resp:
                    text = self._extract_text(resp)
                    results.append(f"git status:\n{text}")
                side.append("git.status")

            elif tool == "git.log":
                max_count = int(s.get("max_count", 5))
                resp = await self._git_log(git, repo_abs, max_count=max_count)
                if resp:
                    text = self._extract_text(resp)
                    results.append(f"git log (últimos {max_count}):\n{text}")
                side.append(f"git.log → {max_count}")

            elif tool == "log.tail":
                p = Path("logs/mcp.jsonl")
                if p.exists():
                    tail = p.read_text(encoding="utf-8").strip().splitlines()[-int(s.get("lines",20)):]
                    results.append("Últimas líneas del log MCP:\n" + "\n".join(tail))
                else:
                    results.append("Log MCP vacío.")
                side.append("log.tail")

            # ---------- stats.* ----------
            if tool == "stats.player_summary":
                # descubrimos la tool por keywords en caso de nombres diferentes
                tname = await stats.find_tool(["player_summary"]) or "player_summary"
                resp = await stats.call_tool(tname, {"player": s.get("player","")})
                results.append(self._extract_text(resp) or str(resp.model_dump()))
                side.append("stats.player_summary")

            elif tool == "stats.top_scorers":
                tname = await stats.find_tool(["top_scorers"]) or "top_scorers"
                resp = await stats.call_tool(tname, {"season": int(s.get("season",0)),
                                                     "n": int(s.get("n",10))})
                results.append(self._extract_text(resp) or str(resp.model_dump()))
                side.append(f"stats.top_scorers → {s.get('season')}")

            elif tool == "stats.compare_players":
                tname = await stats.find_tool(["compare_players"]) or "compare_players"
                resp = await stats.call_tool(tname, {"player_a": s.get("player_a",""),
                                                     "player_b": s.get("player_b",""),
                                                     "basis": s.get("basis","per_game")})
                results.append(self._extract_text(resp) or str(resp.model_dump()))
                side.append("stats.compare_players")

            elif tool == "stats.team_summary":
                tname = await stats.find_tool(["team_summary"]) or "team_summary"
                resp = await stats.call_tool(tname, {"season": int(s.get("season",0)),
                                                     "team": s.get("team","")})
                results.append(self._extract_text(resp) or str(resp.model_dump()))
                side.append("stats.team_summary")

            else:
                side.append(f"(ignored unknown tool: {tool})")

        reply = plan.get("final_reply") or "Listo. He ejecutado las acciones solicitadas."
        return reply, side, results
