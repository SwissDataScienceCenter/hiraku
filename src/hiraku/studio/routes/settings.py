"""Local Studio preferences routes."""

from __future__ import annotations

import os
import shlex
import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from ...persistence.storage import (
    move_studio_data,
    save_studio_preferences,
    studio_data_dir,
    studio_preferences,
    wandb_api_key_from_netrc,
)
from ..responses import HealthResponse, SettingsResponse, SettingsUpdateResponse

router = APIRouter(tags=["settings"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return {"status": "ok"}


@router.get("/api/v1/settings", response_model=SettingsResponse)
def get_settings(request: Request) -> SettingsResponse:
    preferences = studio_preferences()
    ssh_config = Path.home() / ".ssh" / "config"
    hosts: dict[str, dict[str, str]] = {}
    active_hosts: list[str] = []
    if ssh_config.is_file():
        for line in ssh_config.read_text(errors="replace").splitlines():
            try:
                parts = shlex.split(line, comments=True)
            except ValueError:
                continue
            if len(parts) < 2:
                continue
            if parts[0].lower() == "host":
                active_hosts = [
                    host
                    for host in parts[1:]
                    if not any(char in host for char in "*?!")
                ]
            elif parts[0].lower() in {"match", "include"}:
                active_hosts = []
            elif active_hosts:
                for host in active_hosts:
                    hosts.setdefault(host, {})[parts[0]] = " ".join(parts[1:])
    return {
        "data_dir": str(studio_data_dir()),
        "auto_discover_agents": preferences.get("auto_discover_agents", True),
        "ssh_hosts": [
            {"name": name, "options": options}
            for name, options in sorted(hosts.items())
        ],
        "wandb_api_key_set": request.app.state.wandb_api_key_source is not None,
        "wandb_api_key_source": request.app.state.wandb_api_key_source,
    }


@router.put(
    "/api/v1/settings",
    response_model=SettingsUpdateResponse,
    response_model_exclude_none=True,
)
def update_settings(
    payload: dict[str, str | bool],
    request: Request,
) -> SettingsUpdateResponse:
    if "auto_discover_agents" in payload:
        enabled = payload["auto_discover_agents"]
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=422, detail="Expected a boolean value")
        save_studio_preferences(auto_discover_agents=enabled)
        request.app.state.agent_registry.refresh()
        return {"status": "saved"}
    if "check_data_dir" in payload:
        value = payload["check_data_dir"]
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail="Expected a path string")
        destination = Path(value).expanduser().resolve()
        parent = destination.parent
        if destination == studio_data_dir().resolve():
            raise HTTPException(status_code=400, detail="Choose a different location")
        if destination.exists():
            raise HTTPException(status_code=400, detail="Destination already exists")
        if not parent.is_dir() or not os.access(parent, os.W_OK):
            raise HTTPException(
                status_code=400,
                detail="Destination parent must exist and be writable",
            )
        return {"data_dir": str(destination), "status": "ready"}
    if "data_dir" in payload:
        value = payload["data_dir"]
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail="Expected a path string")
        engine = request.app.state.engine
        with engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA wal_checkpoint(FULL)")
        try:
            destination = move_studio_data(Path(value))
        except (OSError, shutil.Error) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"data_dir": str(destination), "restart_required": "true"}
    if "wandb_api_key" in payload:
        value = payload["wandb_api_key"]
        if not isinstance(value, str):
            raise HTTPException(status_code=422, detail="Expected a key string")
        key = value.strip()
        save_studio_preferences(wandb_api_key=key)
        if key:
            os.environ["WANDB_API_KEY"] = key
            request.app.state.wandb_api_key_source = "studio"
        else:
            os.environ.pop("WANDB_API_KEY", None)
            netrc_key = wandb_api_key_from_netrc()
            if netrc_key:
                os.environ["WANDB_API_KEY"] = netrc_key
                request.app.state.wandb_api_key_source = "netrc"
            else:
                request.app.state.wandb_api_key_source = None
        return {"status": "saved"}
    raise HTTPException(status_code=400, detail="No supported settings provided")
