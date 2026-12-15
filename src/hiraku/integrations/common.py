"""Shared filesystem helpers for bundled agent resources."""

import shutil
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any


def install_resources(resource: str, destination: Path) -> None:
    source = files("hiraku.resources").joinpath(resource)
    with as_file(source) as directory:
        shutil.copytree(directory, destination, dirs_exist_ok=True)


def mcp_server(root: Path) -> dict[str, Any]:
    if (root / "uv.lock").is_file():
        return {"command": "uv", "args": ["run", "hiraku", "mcp", "serve"]}
    return {"command": "hiraku", "args": ["mcp", "serve"]}
