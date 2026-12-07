"""Claude Code integration."""

from pathlib import Path

from .common import install_json_mcp, install_resources, mcp_server


def install(
    root: Path, *, skills: bool = True, mcp: bool = True, subagents: bool = True
) -> None:
    if skills:
        install_resources("skills", root / ".claude/skills")
    if subagents:
        install_resources("agents/claude", root / ".claude/agents")
    if mcp:
        install_json_mcp(root / ".mcp.json", mcp_server(root))
