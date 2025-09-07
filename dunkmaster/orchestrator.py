from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import json
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from openai import OpenAI
from dunkmaster.mcp_client import LocalMCP
from dunkmaster.logger import log_mcp

# ---------------- Router: ask LLM for a JSON plan ----------------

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
)

@dataclass
class OrchestratorState:
    """Holds conversation-level state for MCP operations."""
    current_repo: Optional[str] = None  # absolute path
    fs: Optional[LocalMCP] = None
    git: Optional[LocalMCP] = None

class Orchestrator:
    """Turns natural language into a plan, then executes the plan."""
    def __init__(self, default_repo: Optional[str] = None):
        self.client = OpenAI()
        self.state = OrchestratorState(current_repo=default_repo)

    def _parse_json(self, text: str) -> Dict[str, Any]:
        try:
            return json.loads(text)
        except Exception:
            start = text.find("{")
            end = text.rfind("}")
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

    # ---------------- Helpers ----------------

    def _resolve_repo(self, plan_repo: Optional[str]) -> str:
        base = Path(plan_repo).expanduser().resolve() if plan_repo else None
        if base is None:
            if self.state.current_repo:
                return str(Path(self.state.current_repo).resolve())
            return str(Path.cwd().resolve())
        self.state.current_repo = str(base)
        return str(base)

    def _abs_in_repo(self, repo_abs: str, path: str) -> str:
        """Return an absolute path guaranteed to live under repo_abs."""
        p = Path(path)
        if p.is_absolute():
            # If absolute but outside repo, clamp to repo by filename to pass FS root checks
            try:
                p.relative_to(repo_abs)
                return str(p)
            except Exception:
                return str(Path(repo_abs) / p.name)
        return str(Path(repo_abs) / p)

    # Ensure FS/Git servers and repo folder
    async def _ensure_fs(self, repo_abs: str) -> LocalMCP:
        Path(repo_abs).mkdir(parents=True, exist_ok=True)  # make sure root exists
        if self.state.fs and self.state.fs.connected:
            return self.state.fs
        fs = LocalMCP.filesystem(repo_abs)
        await fs.connect()
        self.state.fs = fs
        return fs

    def _ensure_local_git_repo(self, repo_abs: str):
        if not (Path(repo_abs) / ".git").exists():
            # Initialize repo locally so Git MCP starts reliably
            subprocess.run(["git", "init", repo_abs], check=True)

    async def _ensure_git(self, repo_abs: str) -> LocalMCP:
        Path(repo_abs).mkdir(parents=True, exist_ok=True)
        self._ensure_local_git_repo(repo_abs)  # <-- makes server startup robust
        if self.state.git and self.state.git.connected:
            return self.state.git
        git = LocalMCP.git(repo_abs)
        await git.connect()
        self.state.git = git
        return git

    # ---------------- File/Git operations ----------------

    async def _fs_write(self, fs: LocalMCP, repo_abs: str, path: str, content: str, mode: str = "overwrite"):
        # Discover write tool
        write_tool = await fs.find_tool(["write_file"]) or await fs.find_tool(["write","file"]) or await fs.find_tool(["write"])
        if not write_tool:
            raise RuntimeError("Filesystem MCP has no 'write' tool")

        abs_path = self._abs_in_repo(repo_abs, path)

        if mode == "append":
            # Try to read current text
            try:
                read_tool = await fs.find_tool(["read_file"]) or await fs.find_tool(["read","file"]) or await fs.find_tool(["read"])
                if read_tool:
                    cur = await fs.call_tool(read_tool, {"path": abs_path})
                    current_text = ""
                    if getattr(cur, "content", None):
                        blk = cur.content[0]
                        current_text = getattr(blk, "text", "") or ""
                    if current_text and not current_text.endswith("\n"):
                        current_text += "\n"
                    content = current_text + content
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

    # ---------------- Execute plan ----------------

    async def execute(self, plan: Dict[str, Any]) -> Tuple[str, List[str]]:
        repo_abs = self._resolve_repo(plan.get("repo_path"))
        steps = plan.get("steps", [])
        side: List[str] = []

        need_fs = any(s.get("tool","").startswith("fs.") for s in steps)
        need_git = any(s.get("tool","").startswith("git.") for s in steps)

        fs = await self._ensure_fs(repo_abs) if need_fs else None
        git = await self._ensure_git(repo_abs) if need_git else None

        for s in steps:
            tool = s.get("tool","")
            if tool == "fs.write":
                path = s.get("path","")
                mode = s.get("mode","overwrite")
                content = s.get("content","")
                await self._fs_write(fs, repo_abs, path, content, mode=mode)
                side.append(f"fs.write → {path}")
            elif tool == "fs.read":
                path = s.get("path","")
                # read_file
                read_tool = await fs.find_tool(["read_file"]) or await fs.find_tool(["read","file"]) or await fs.find_tool(["read"])
                if not read_tool:
                    raise RuntimeError("Filesystem MCP has no 'read' tool")
                abs_path = self._abs_in_repo(repo_abs, path)
                await fs.call_tool(read_tool, {"path": abs_path})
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
                await self._git_status(git, repo_abs)
                side.append("git.status")
            elif tool == "git.log":
                max_count = int(s.get("max_count", 5))
                await self._git_log(git, repo_abs, max_count=max_count)
                side.append(f"git.log → {max_count}")
            elif tool == "log.tail":
                p = Path("logs/mcp.jsonl")
                if p.exists():
                    tail = p.read_text(encoding="utf-8").strip().splitlines()[-int(s.get("lines",20)):]
                    side.append("log.tail →\n" + "\n".join(tail))
                else:
                    side.append("log.tail → (no entries yet)")
            else:
                side.append(f"(ignored unknown tool: {tool})")

        reply = plan.get("final_reply") or "Listo. He ejecutado las acciones solicitadas."
        return reply, side
