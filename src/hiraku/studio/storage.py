"""Paths for persistent Hiraku Studio data."""

from __future__ import annotations

import json
import netrc
import os
import shutil
import sqlite3
from pathlib import Path


def studio_data_dir() -> Path:
    configured = _settings_path()
    if configured.is_file():
        try:
            value = json.loads(configured.read_text()).get("data_dir")
            if value:
                return Path(value).expanduser()
        except (OSError, ValueError, AttributeError):
            pass
    return Path.home() / ".local" / "share" / "hiraku"


def _settings_path() -> Path:
    return Path.home() / ".config" / "hiraku" / "studio.json"


def studio_preferences() -> dict:
    try:
        return json.loads(_settings_path().read_text())
    except (OSError, ValueError):
        return {}


def wandb_api_key_from_netrc() -> str | None:
    try:
        credentials = netrc.netrc(str(Path.home() / ".netrc")).authenticators(
            "api.wandb.ai"
        )
    except (OSError, netrc.NetrcParseError):
        return None
    return credentials[2] if credentials else None


def save_studio_preferences(**updates: str | bool) -> None:
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    preferences = studio_preferences()
    preferences.update(updates)
    path.write_text(json.dumps(preferences, indent=2) + "\n")
    os.chmod(path, 0o600)


def move_studio_data(destination: Path) -> Path:
    current = studio_data_dir().expanduser().resolve()
    destination = destination.expanduser().resolve()
    if current == destination:
        return current
    if destination.exists():
        raise FileExistsError(f"Destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(current, destination)
    save_studio_preferences(data_dir=str(destination))
    return destination


def migrate_legacy_database(database: Path) -> None:
    """Copy the previous default database as a consistent SQLite snapshot."""
    legacy = Path.home() / ".hiraku" / "studio" / "studio.sqlite"
    if database.exists() or not legacy.is_file():
        return
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(legacy) as source, sqlite3.connect(database) as target:
        source.backup(target)
