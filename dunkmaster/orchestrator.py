# -*- coding: utf-8 -*-
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import json
import subprocess
from typing import Any, Dict, List, Optional, Tuple
import os

from openai import OpenAI
from dunkmaster.mcp_client import LocalMCP, RemoteMCP, JsonRpcMCP


# Router / planner system prompt:
ROUTER_SYSTEM = (
    "You are an action planner for a developer assistant that can call these MCP servers:\n"
    "- filesystem MCP (root = repo_path) for reading/writing files\n"
    "- git MCP (repository = repo_path) for staging/committing/log/status\n"
    "- stats MCP (local NBA CSV analytics)\n"
    "- remote MCP (HTTP in the cloud) with tools: echo, uppercase, word_count\n\n"
    "Convert the user's natural-language request (Spanish or English) into a STRICT JSON plan.\n"
    "Always return only a JSON object; no extra text. Schema:\n"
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
    '    {"tool":"log.tail","lines":20},\n'
    '    {"tool":"stats.player_summary","player":"Michael Jordan"},\n'
    '    {"tool":"stats.top_scorers","season":1996,"n":10},\n'
    '    {"tool":"stats.compare_players","player_a":"Michael Jordan","player_b":"LeBron James","basis":"per_36"},\n'
    '    {"tool":"stats.team_summary","season":1996,"team":"Chicago Bulls"},\n'
    '    {"tool":"remote.uppercase","text":"Go Bulls"},\n'
    '    {"tool":"remote.echo","text":"Hola desde la nube"},\n'
    '    {"tool":"remote.word_count","text":"esta es una frase"}\n'
    "  ],\n"
    '  "final_reply": "one-paragraph friendly response to the user (Spanish)."\n'
    "}\n\n"
    "Rules:\n"
    "- If the user says 'add a line to README', use fs.write with mode='append'.\n"
    "- Commit ONLY if the user asks to commit (e.g., 'haz commit', 'guárdalo en git'). Otherwise skip commit.\n"
    "- When a repo is mentioned, set repo_path; else leave it empty to keep current.\n"
    "- Prefer short, specific plans (1–4 steps). Avoid extra work.\n"
    "- If the request is purely informational (no file/git/log/stat/remote action), return steps: [].\n"
)


@dataclass
class OrchestratorState:
    current_repo: Optional[str] = None  # absolute path
    fs: Optional[LocalMCP] = None
    git: Optional[LocalMCP] = None
    stats: Optional[LocalMCP] = None
    remote: Optional[RemoteMCP] = None


class Orchestrator:
    def __init__(self, default_repo: Optional[str] = None):
        self.client = OpenAI()
        self.state = OrchestratorState(current_repo=default_repo)

    # ---------------- planning ----------------

    def _router_model(self) -> str:
        return os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

    def _parse_json(self, text: str) -> Dict[str, Any]:
        try:
            return json.loads(text)
        except Exception:
            start = text.find("{")
            end = text.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(text[start : end + 1])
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

    # ---------------- helpers ----------------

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

    async def _ensure_stats(self) -> LocalMCP | JsonRpcMCP:
        if self.state.stats and self.state.stats.connected:
            return self.state.stats
        url = os.getenv("STATS_MCP_URL")
        if url:
            stats = JsonRpcMCP(url, server_name="stats-jsonrpc")
            await stats.connect()
            self.state.stats = stats  # type: ignore[assignment]
            return stats
        # fallback: spawn via stdio (como ya lo tenías)
        sp = os.getenv("STATS_MCP_PATH")
        dp = os.getenv("STATS_DATA_PATH")
        if not sp or not dp:
            raise RuntimeError("Set STATS_MCP_URL or STATS_MCP_PATH/STATS_DATA_PATH in .secrets/.env")
        stats = LocalMCP.stats(sp, dp)
        await stats.connect()
        self.state.stats = stats
        return stats

    async def _ensure_remote(self) -> RemoteMCP:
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
        """Extract text from local MCP pydantic response (tools content)."""
        if getattr(resp, "content", None):
            blk = resp.content[0]
            return getattr(blk, "text", "") or str(blk)
        return ""
    
    @staticmethod
    def _extract_any_text(resp) -> str:
        """Return text from either a pydantic MCP response (.content) or a JSON-RPC dict."""
        # pydantic-style (SDK): resp.content -> [{'text': '...'}]
        if hasattr(resp, "content"):
            try:
                blk = resp.content[0]
                return getattr(blk, "text", "") or str(blk)
            except Exception:
                pass
        # JSON-RPC style (dict): {'content': [{'type':'text','text':'...'}]}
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
        """Extract text from remote MCP HTTP response: {'content':[{'type':'text','text':'...'}]}"""
        try:
            items = resp_dict.get("content", [])
            if items and isinstance(items, list):
                return str(items[0].get("text", ""))
        except Exception:
            pass
        return ""

    # ---------------- file/git ops ----------------

    async def _fs_write(
        self,
        fs: LocalMCP,
        repo_abs: str,
        path: str,
        content: str,
        mode: str = "overwrite",
    ):
        write_tool = (
            await fs.find_tool(["write_file"])
            or await fs.find_tool(["write", "file"])
            or await fs.find_tool(["write"])
        )
        if not write_tool:
            raise RuntimeError("Filesystem MCP has no 'write' tool")
        abs_path = self._abs_in_repo(repo_abs, path)
        if mode == "append":
            try:
                read_tool = (
                    await fs.find_tool(["read_file"])
                    or await fs.find_tool(["read", "file"])
                    or await fs.find_tool(["read"])
                )
                if read_tool:
                    cur = await fs.call_tool(read_tool, {"path": abs_path})
                    current = self._extract_local_text(cur)
                    if current and not current.endswith("\n"):
                        current += "\n"
                    content = current + content
            except Exception:
                # If reading fails, fall back to write-only append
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
        commit_tool = await git.find_tool(["git_commit"]) or await git.find_tool(
            ["commit"]
        )
        if not commit_tool:
            raise RuntimeError("Git MCP has no 'git_commit' tool")
        return await git.call_tool(
            commit_tool, {"repo_path": repo_abs, "message": message}
        )

    async def _git_status(self, git: LocalMCP, repo_abs: str):
        status_tool = await git.find_tool(["git_status"]) or await git.find_tool(
            ["status"]
        )
        if status_tool:
            return await git.call_tool(status_tool, {"repo_path": repo_abs})
        return None

    async def _git_log(self, git: LocalMCP, repo_abs: str, max_count: int = 5):
        log_tool = await git.find_tool(["git_log"]) or await git.find_tool(["log"])
        if log_tool:
            return await git.call_tool(
                log_tool, {"repo_path": repo_abs, "max_count": int(max_count)}
            )
        return None

    # ---------------- execute plan ----------------

    async def execute(self, plan: Dict[str, Any]) -> Tuple[str, List[str], List[str]]:
        repo_abs = self._resolve_repo(plan.get("repo_path"))
        steps = plan.get("steps", [])
        side: List[str] = []
        results: List[str] = []

        need_fs = any(s.get("tool", "").startswith("fs.") for s in steps)
        need_git = any(s.get("tool", "").startswith("git.") for s in steps)
        need_stats = any(s.get("tool", "").startswith("stats.") for s in steps)
        need_remote = any(s.get("tool", "").startswith("remote.") for s in steps)

        fs = await self._ensure_fs(repo_abs) if need_fs else None
        git = await self._ensure_git(repo_abs) if need_git else None
        stats = await self._ensure_stats() if need_stats else None
        remote = await self._ensure_remote() if need_remote else None

        for s in steps:
            t = s.get("tool", "")

            # ---------- filesystem ----------
            if t == "fs.write":
                path = s.get("path", "")
                mode = s.get("mode", "overwrite")
                content = s.get("content", "")
                await self._fs_write(fs, repo_abs, path, content, mode=mode)  # type: ignore[arg-type]
                side.append(f"fs.write → {path}")
                continue

            if t == "fs.read":
                path = s.get("path", "")
                read_tool = await fs.find_tool(["read_file"]) or await fs.find_tool(["read", "file"]) or await fs.find_tool(["read"])  # type: ignore[union-attr]
                if not read_tool:
                    raise RuntimeError("Filesystem MCP has no 'read' tool")
                abs_path = self._abs_in_repo(repo_abs, path)
                resp = await fs.call_tool(read_tool, {"path": abs_path})  # type: ignore[union-attr]
                text = self._extract_local_text(resp)
                results.append(f"Contenido de {path}:\n{text}")
                side.append(f"fs.read → {path}")
                continue

            # ---------- git ----------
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
                message = s.get("message", "update via MCP")
                await self._git_commit(git, repo_abs, message)  # type: ignore[arg-type]
                side.append(f"git.commit → '{message}'")
                continue

            if t == "git.status":
                resp = await self._git_status(git, repo_abs)  # type: ignore[arg-type]
                if resp:
                    text = self._extract_local_text(resp)
                    results.append(f"git status:\n{text}")
                side.append("git.status")
                continue

            if t == "git.log":
                max_count = int(s.get("max_count", 5))
                resp = await self._git_log(git, repo_abs, max_count=max_count)  # type: ignore[arg-type]
                if resp:
                    text = self._extract_local_text(resp)
                    results.append(f"git log (últimos {max_count}):\n{text}")
                side.append(f"git.log → {max_count}")
                continue

            if t == "log.tail":
                p = Path("logs/mcp.jsonl")
                if p.exists():
                    tail = (
                        p.read_text(encoding="utf-8")
                        .strip()
                        .splitlines()[-int(s.get("lines", 20)) :]
                    )
                    results.append("Últimas líneas del log MCP:\n" + "\n".join(tail))
                else:
                    results.append("Log MCP vacío.")
                side.append("log.tail")
                continue

            # ---------- stats (local MCP) ----------
            if t == "stats.player_summary":
                tname = await stats.find_tool(["player_summary"]) or "player_summary"  # type: ignore[union-attr]
                resp = await stats.call_tool(tname, {"player": s.get("player", "")})  # type: ignore[union-attr]
                txt = self._extract_any_text(resp)
                results.append(txt or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp)))
                side.append("stats.player_summary")
                continue

            if t == "stats.top_scorers":
                tname = await stats.find_tool(["top_scorers"]) or "top_scorers"  # type: ignore[union-attr]
                resp = await stats.call_tool(tname, {"season": int(s.get("season", 0)), "n": int(s.get("n", 10))})  # type: ignore[union-attr]
                txt = self._extract_any_text(resp)
                results.append(txt or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp)))
                side.append(f"stats.top_scorers → {s.get('season')}")
                continue

            if t == "stats.compare_players":
                tname = await stats.find_tool(["compare_players"]) or "compare_players"  # type: ignore[union-attr]
                resp = await stats.call_tool(
                    tname,
                    {
                        "player_a": s.get("player_a", ""),
                        "player_b": s.get("player_b", ""),
                        "basis": s.get("basis", "per_game"),
                    },
                )  # type: ignore[union-attr]
                txt = self._extract_any_text(resp)
                results.append(txt or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp)))
                side.append("stats.compare_players")
                continue

            if t == "stats.team_summary":
                tname = await stats.find_tool(["team_summary"]) or "team_summary"  # type: ignore[union-attr]
                resp = await stats.call_tool(tname, {"season": int(s.get("season", 0)), "team": s.get("team", "")})  # type: ignore[union-attr]
                txt = self._extract_any_text(resp)
                results.append(txt or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp)))
                side.append("stats.team_summary")
                continue

            # ---------- remote (HTTP MCP in Cloud Run) ----------
            if t == "remote.echo":
                name = (await remote.find_tool(["echo"])) or "echo"  # type: ignore[union-attr]
                resp = await remote.call_tool(name, {"text": s.get("text", "")})  # type: ignore[union-attr]
                txt = self._extract_any_text(resp)
                results.append(txt or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp)))
                side.append("remote.echo")
                continue

            if t == "remote.uppercase":
                name = (await remote.find_tool(["uppercase"])) or "uppercase"  # type: ignore[union-attr]
                resp = await remote.call_tool(name, {"text": s.get("text", "")})  # type: ignore[union-attr]
                txt = self._extract_any_text(resp)
                results.append(txt or (resp.model_dump_json() if hasattr(resp, "model_dump_json") else str(resp)))
                side.append("remote.uppercase")
                continue

            if t == "remote.word_count":
                name = (await remote.find_tool(["word_count"])) or "word_count"  # type: ignore[union-attr]
                resp = await remote.call_tool(name, {"text": s.get("text", "")})  # type: ignore[union-attr]
                txt = self._extract_any_text(resp)
                results.append("word_count=" + txt if txt else "word_count=?")
                side.append("remote.word_count")
                continue

            # ---------- fallback ----------
            side.append(f"(ignored unknown tool: {t})")

        reply = (
            plan.get("final_reply") or "Listo. He ejecutado las acciones solicitadas."
        )
        return reply, side, results
