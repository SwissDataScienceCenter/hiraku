"""Local agent and compute capabilities for a Hiraku project."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ...persistence.database import ProjectRow
from ..dependencies import get_db, require_project
from ..responses import AgentSettingsResponse, RuntimeResponse
from ..schemas import AgentSettingsUpdate

router = APIRouter(prefix="/api/v1/projects/{project_id}/runtime", tags=["runtime"])


@router.get("", response_model=RuntimeResponse)
def local_runtime(
    project_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> RuntimeResponse:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    from ...compute.runner import _executors

    registry = request.app.state.agent_registry
    infos = registry.available()
    agents = {name: info.status.value for name, info in infos.items()}
    capabilities = _executors() + [
        f"acp:{name}" for name, status in agents.items() if status != "unavailable"
    ]
    return {
        "id": "local",
        "name": "This computer",
        "online": True,
        "capabilities": capabilities,
        "agents": agents,
        "agent_details": {
            name: {
                "name": info.name,
                "registered": info.registered,
                "status": info.status.value,
                "source": info.source,
                "reason": info.reason,
            }
            for name, info in infos.items()
        },
        "enabled_agents": {
            name: project.agent_settings.get(name, registry.enabled_by_default(name))
            for name in infos
        },
        "executors": _executors(),
    }


@router.post("/discovery/refresh", response_model=RuntimeResponse)
def refresh_agent_discovery(
    project_id: str,
    request: Request,
    db: Session = Depends(get_db),
) -> RuntimeResponse:
    require_project(project_id, db)
    request.app.state.agent_registry.refresh()
    return local_runtime(project_id, request, db)


@router.put("/agents", response_model=AgentSettingsResponse)
def update_local_agents(
    project_id: str,
    body: AgentSettingsUpdate,
    request: Request,
    db: Session = Depends(get_db),
) -> AgentSettingsResponse:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    agents = body.agents
    registry = request.app.state.agent_registry
    available = registry.available_ids()
    if not isinstance(agents, dict) or any(
        not isinstance(name, str)
        or not isinstance(enabled, bool)
        or (enabled and name not in available)
        for name, enabled in agents.items()
    ):
        raise HTTPException(status_code=422, detail="Invalid agent settings")
    project.agent_settings = agents
    db.commit()
    return {"agents": agents}
