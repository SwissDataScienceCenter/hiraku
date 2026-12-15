"""Pi integration."""

from pathlib import Path

from .common import install_json_mcp


def install(
    root: Path, *, skills: bool = True, mcp: bool = True, subagents: bool = True
) -> None:
    if mcp:
        install_json_mcp(root / ".pi/mcp.json", root)
