"""Local agent and compute capabilities for a Hiraku project."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..api_dependencies import current_user, get_db, require_member
from ..database import ProjectRow, User

router = APIRouter(prefix="/api/v1/projects/{project_id}/runtime", tags=["runtime"])


@router.get("")
def local_runtime(
    project_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_member(project_id, db, user)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    from ..agents.registry import AgentRegistry
    from ..runner import _executors

    registry = AgentRegistry()
    agents = registry.statuses()
    capabilities = _executors() + [
        f"acp:{name}" for name, status in agents.items() if status != "unavailable"
    ]
    return {
        "id": "local",
        "name": "This computer",
        "online": True,
        "capabilities": capabilities,
        "agents": agents,
        "enabled_agents": {
            "opencode": True,
            **json.loads(project.agent_settings_json or "{}"),
        },
        "executors": _executors(),
    }


@router.put("/agents")
def update_local_agents(
    project_id: str,
    body: dict[str, Any],
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, dict[str, bool]]:
    require_member(project_id, db, user, {"owner", "editor"})
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    from ..agents.registry import AgentRegistry

    agents = body.get("agents")
    available = AgentRegistry().available_ids()
    if not isinstance(agents, dict) or any(
        not isinstance(name, str)
        or not isinstance(enabled, bool)
        or (name != "opencode" and name not in available)
        for name, enabled in agents.items()
    ):
        raise HTTPException(status_code=422, detail="Invalid agent settings")
    agents = {"opencode": True, **agents}
    project.agent_settings_json = json.dumps(agents)
    db.commit()
    return {"agents": agents}
