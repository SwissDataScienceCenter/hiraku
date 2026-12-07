"""Claude Code integration."""

import subprocess
from pathlib import Path
from shutil import which

from .common import install_resources


def install(
    root: Path, *, skills: bool = True, mcp: bool = True, subagents: bool = True
) -> None:
    if not which("claude"):
        return
    if skills:
        install_resources("skills", root / ".claude/skills")
    if subagents:
        install_resources("agents/claude", root / ".claude/agents")
    if mcp:
        subprocess.run(
            [
                "claude",
                "mcp",
                "add",
                "--scope",
                "local",
                "hiraku",
                "--",
                "uv",
                "run",
                "hiraku",
                "mcp",
                "serve",
            ],
            cwd=root,
        )
