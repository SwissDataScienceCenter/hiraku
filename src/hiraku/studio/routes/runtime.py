"""Local agent and compute capabilities for a Hiraku project."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ...persistence.database import ProjectRow
from ..dependencies import get_db, require_project
from ..responses import AgentSettingsResponse, RuntimeResponse
from ..schemas import AgentSettingsUpdate

router = APIRouter(prefix="/api/v1/projects/{project_id}/runtime", tags=["runtime"])


@router.get("", response_model=RuntimeResponse)
def local_runtime(
    project_id: str,
    db: Session = Depends(get_db),
) -> RuntimeResponse:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    from ...agents.registry import AgentRegistry
    from ...compute.runner import _executors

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
            **project.agent_settings,
        },
        "executors": _executors(),
    }


@router.put("/agents", response_model=AgentSettingsResponse)
def update_local_agents(
    project_id: str,
    body: AgentSettingsUpdate,
    db: Session = Depends(get_db),
) -> AgentSettingsResponse:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    from ...agents.registry import AgentRegistry

    agents = body.agents
    available = AgentRegistry().available_ids()
    if not isinstance(agents, dict) or any(
        not isinstance(name, str)
        or not isinstance(enabled, bool)
        or (name != "opencode" and name not in available)
        for name, enabled in agents.items()
    ):
        raise HTTPException(status_code=422, detail="Invalid agent settings")
    agents = {"opencode": True, **agents}
    project.agent_settings = agents
    db.commit()
    return {"agents": agents}
