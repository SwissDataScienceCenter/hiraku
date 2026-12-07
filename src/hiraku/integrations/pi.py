"""Pi integration."""

import subprocess
from pathlib import Path
from shutil import which


def install(
    root: Path, *, skills: bool = True, mcp: bool = True, subagents: bool = True
) -> None:
    if not which("pi"):
        return
    if mcp:
        subprocess.run(
            [
                "pi",
                "mcp",
                "add",
                "hiraku",
                "--local",
                "--",
                "uv",
                "run",
                "hiraku",
                "mcp",
                "serve",
            ],
            cwd=root,
        )
