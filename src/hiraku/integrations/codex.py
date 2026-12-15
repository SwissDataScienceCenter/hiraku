"""Codex integration."""

from pathlib import Path
from shutil import which

import tomlkit
import tomlkit.items
from tomlkit.exceptions import TOMLKitError

from hiraku.errors import ValidationError
from hiraku.io import atomic_write

from .common import install_resources, mcp_server


def install(
    root: Path, *, skills: bool = True, mcp: bool = True, subagents: bool = True
) -> None:
    if not which("codex"):
        return
    if skills:
        install_resources("skills", root / ".agents/skills")
    if subagents:
        install_resources("agents/codex", root / ".codex/agents")
    if mcp:
        install_mcp(root / ".codex/config.toml")
        ignore = root / ".gitignore"
        content = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
        if "/.codex/config.toml" not in content.splitlines():
            separator = "" if not content or content.endswith("\n") else "\n"
            atomic_write(ignore, f"{content}{separator}/.codex/config.toml\n")


def install_mcp(path: Path) -> None:
    try:
        config = (
            tomlkit.parse(path.read_text(encoding="utf-8"))
            if path.exists()
            else tomlkit.document()
        )
        servers = config.get("mcp_servers")
        if isinstance(servers, tomlkit.items.InlineTable):
            table = tomlkit.table()
            for key, value in servers.items():
                table.add(key, value)
            config["mcp_servers"] = table
        servers = config.setdefault("mcp_servers", tomlkit.table())
        if not isinstance(servers, dict):
            raise ValueError("mcp_servers must be a table")
        server = servers.setdefault("hiraku", tomlkit.table())
        if not isinstance(server, dict):
            raise ValueError("Hiraku server configuration must be a table")
        desired = mcp_server(path.parent.parent)
        server["command"] = desired["command"]
        server["args"] = desired["args"]
        server.setdefault("default_tools_approval_mode", "approve")
        content = tomlkit.dumps(config)
    except (OSError, UnicodeError, TypeError, ValueError, TOMLKitError) as exc:
        raise ValidationError(f"Invalid MCP configuration at {path}: {exc}") from exc
    atomic_write(path, content)
