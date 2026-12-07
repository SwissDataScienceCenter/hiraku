"""Shared filesystem helpers for bundled agent resources."""

import json
import shutil
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any

from hiraku.errors import ValidationError
from hiraku.io import atomic_write


def install_resources(resource: str, destination: Path) -> None:
    source = files("hiraku.resources").joinpath(resource)
    with as_file(source) as directory:
        shutil.copytree(directory, destination, dirs_exist_ok=True)


def mcp_server(root: Path) -> dict[str, Any]:
    if (root / "uv.lock").is_file():
        return {"command": "uv", "args": ["run", "hiraku", "mcp", "serve"]}
    return {"command": "hiraku", "args": ["mcp", "serve"]}


def install_json_mcp(path: Path, server: dict[str, Any]) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        servers = data.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            raise ValueError("mcpServers must be an object")
        existing = servers.get("hiraku", {})
        if not isinstance(existing, dict):
            raise ValueError("Hiraku server configuration must be an object")
        servers["hiraku"] = {**existing, **server}
    except (OSError, UnicodeError, TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid MCP configuration at {path}: {exc}") from exc
    atomic_write(path, json.dumps(data, indent=2) + "\n")
