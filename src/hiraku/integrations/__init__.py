"""Install Hiraku resources for supported agent harnesses."""

from pathlib import Path
from typing import Literal

from . import claude, codex, pi

Harness = Literal["claude", "codex", "pi"]
INSTALLERS = {"claude": claude.install, "codex": codex.install, "pi": pi.install}


def install(
    root: Path,
    *,
    harnesses: tuple[Harness, ...] = ("claude", "codex", "pi"),
    skills: bool = True,
    mcp: bool = True,
    subagents: bool = True,
) -> None:
    for harness in harnesses:
        INSTALLERS[harness](root, skills=skills, mcp=mcp, subagents=subagents)
