"""Workflow definition authoring and native execution monitoring."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...errors import ValidationError as HirakuValidationError
from ...persistence.database import (
    AgentSession,
    ProjectEvent,
    WorkflowExecution,
    WorkflowTask,
)
from ...workflows.context import WorkflowContext
from ...workflows.declarative import (
    WorkflowDefinition,
    compile_workflow,
    parse_workflow_yaml,
    validate_workflow_inputs,
    validate_workflow_mapping,
    workflow_yaml,
)
from ..dependencies import get_db, require_project
from ..responses import (
    WorkflowListResponse,
    WorkflowResponse,
    WorkflowTaskResponse,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/workflows", tags=["workflows"])
_STALE_AFTER = timedelta(seconds=45)
_DEFINITION_ID = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
logger = logging.getLogger(__name__)


class WorkflowDefinitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    yaml: str | None = None
    definition: dict[str, Any] | None = None


class WorkflowRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inputs: dict[str, Any] = Field(default_factory=dict)


def _definition_path(project_root: str, definition_id: str) -> Path:
    if not _DEFINITION_ID.fullmatch(definition_id):
        raise HTTPException(status_code=404, detail="Workflow definition not found")
    return Path(project_root) / "hiraku" / "workflows" / definition_id / "workflow.yaml"


def _load_definition(path: Path) -> WorkflowDefinition:
    try:
        return parse_workflow_yaml(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise HTTPException(
            status_code=404, detail="Workflow definition not found"
        ) from exc
    except HirakuValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/definitions")
def list_definitions(
    project_id: str, db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    require_project(project_id, db)
    from ...persistence.database import ProjectRow

    row = db.get(ProjectRow, project_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Project not found")
    directory = Path(row.root_path) / "hiraku" / "workflows"
    items = []
    if directory.is_dir():
        for path in sorted(directory.glob("*/workflow.yaml")):
            try:
                definition = _load_definition(path)
                items.append(
                    {"id": definition.id, "name": definition.name, "error": None}
                )
            except HTTPException as exc:
                items.append(
                    {
                        "id": path.parent.name,
                        "name": path.parent.name,
                        "error": exc.detail,
                    }
                )
    return items


@router.post("/definitions/validate")
def validate_definition(
    project_id: str,
    body: WorkflowDefinitionRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_project(project_id, db)
    try:
        if (body.yaml is None) == (body.definition is None):
            raise HirakuValidationError("Provide either yaml or definition")
        definition = (
            parse_workflow_yaml(body.yaml)
            if body.yaml is not None
            else validate_workflow_mapping(body.definition or {})
        )
    except HirakuValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "definition": definition.model_dump(mode="json", by_alias=True),
        "yaml": workflow_yaml(definition),
        "graph": _definition_topology(definition),
    }


@router.get("/definitions/{definition_id}")
def get_definition(
    project_id: str, definition_id: str, db: Session = Depends(get_db)
) -> dict[str, Any]:
    require_project(project_id, db)
    from ...persistence.database import ProjectRow

    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    path = _definition_path(project.root_path, definition_id)
    definition = _load_definition(path)
    return {
        "definition": definition.model_dump(mode="json", by_alias=True),
        "yaml": workflow_yaml(definition),
        "graph": _definition_topology(definition),
    }


@router.put("/definitions/{definition_id}")
def save_definition(
    project_id: str,
    definition_id: str,
    body: WorkflowDefinitionRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    result = validate_definition(project_id, body, db)
    definition = validate_workflow_mapping(result["definition"])
    if definition.id != definition_id:
        raise HTTPException(status_code=422, detail="Definition ID does not match URL")
    from ...persistence.database import ProjectRow

    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    path = _definition_path(project.root_path, definition_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".yaml.tmp")
    temporary.write_text(result["yaml"], encoding="utf-8")
    temporary.replace(path)
    return result


@router.post("/definitions/{definition_id}/run", status_code=202)
async def run_definition(
    project_id: str,
    definition_id: str,
    body: WorkflowRunRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_project(project_id, db)
    from ...persistence.database import ProjectRow

    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    path = _definition_path(project.root_path, definition_id)
    definition = _load_definition(path)
    try:
        inputs = validate_workflow_inputs(definition, body.inputs)
    except HirakuValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    workflow_id = str(uuid4())
    started = asyncio.get_running_loop().create_future()
    app = request.app

    async def execute() -> None:
        try:
            async with WorkflowContext(
                project_id,
                name=definition.name,
                objective=next(iter(inputs.values()), ""),
                workflow_id=workflow_id,
                session_factory=app.state.sessions,
                manager=app.state.agent_manager,
            ) as context:
                for name, agent in definition.agents.items():
                    context.define_agent(
                        name, agent=agent.agent, title=agent.title or name
                    )
                graph = compile_workflow(
                    definition, context, checkpointer=context.checkpointer
                )
                async for event in context.stream(
                    graph,
                    {"inputs": inputs, "steps": {}},
                    definition_snapshot=definition.model_dump(
                        mode="json", by_alias=True
                    ),
                ):
                    if event.get("kind") == "workflow.started" and not started.done():
                        started.set_result(None)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if not started.done():
                started.set_exception(exc)
            logger.exception("Declarative workflow %s failed", workflow_id)

    task = asyncio.create_task(execute(), name=f"hiraku-workflow-{workflow_id}")
    app.state.workflow_tasks.add(task)
    task.add_done_callback(app.state.workflow_tasks.discard)
    try:
        await asyncio.wait_for(asyncio.shield(started), timeout=20)
    except Exception as exc:
        task.cancel()
        raise HTTPException(
            status_code=500, detail=f"Could not start workflow: {exc}"
        ) from exc
    return {"workflow_id": workflow_id}


def _definition_topology(definition: WorkflowDefinition) -> dict[str, Any]:
    nodes = [
        {
            "id": step.id,
            "name": step.id,
            "metadata": {"agent": step.agent, "type": step.type},
        }
        for step in definition.steps
    ]
    nodes.extend(
        [
            {"id": "__start__", "name": "__start__", "metadata": {}},
            {"id": "__end__", "name": "__end__", "metadata": {}},
        ]
    )
    targets = {connection.to for connection in definition.connections}
    edges = []
    for step in definition.steps:
        if step.id not in targets:
            edges.append(
                {
                    "source": "__start__",
                    "target": step.id,
                    "conditional": False,
                    "label": None,
                }
            )
    for connection in definition.connections:
        sources = (
            [connection.from_]
            if isinstance(connection.from_, str)
            else connection.from_
        )
        edges.extend(
            {
                "source": source,
                "target": connection.to,
                "conditional": False,
                "label": None,
            }
            for source in sources
        )
    sources = {
        source
        for connection in definition.connections
        for source in (
            [connection.from_]
            if isinstance(connection.from_, str)
            else connection.from_
        )
    }
    for step in definition.steps:
        if step.id not in sources:
            edges.append(
                {
                    "source": step.id,
                    "target": "__end__",
                    "conditional": False,
                    "label": None,
                }
            )
    return {"nodes": nodes, "edges": edges}


@router.get("", response_model=WorkflowListResponse)
def list_workflows(
    project_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_project(project_id, db)
    cursor = (
        db.scalar(
            select(func.max(ProjectEvent.id)).where(
                ProjectEvent.project_id == project_id
            )
        )
        or 0
    )
    rows = db.scalars(
        select(WorkflowExecution)
        .where(WorkflowExecution.project_id == project_id)
        .order_by(WorkflowExecution.started_at.desc())
    )
    result = []
    for row in rows:
        item = _workflow_summary(row)
        item["participating_agents"] = [
            {"id": session_id, "title": title, "agent": agent}
            for session_id, title, agent in db.execute(
                select(AgentSession.id, AgentSession.title, AgentSession.agent)
                .join(WorkflowTask, WorkflowTask.session_id == AgentSession.id)
                .where(WorkflowTask.workflow_id == row.id)
                .distinct()
            )
        ]
        result.append(item)
    return {"items": result, "event_cursor": cursor}


@router.get("/{workflow_id}", response_model=WorkflowResponse)
def get_workflow(
    project_id: str,
    workflow_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_project(project_id, db)
    row = db.get(WorkflowExecution, workflow_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="Workflow execution not found")
    cursor = (
        db.scalar(
            select(func.max(ProjectEvent.id)).where(
                ProjectEvent.project_id == project_id
            )
        )
        or 0
    )
    tasks = db.scalars(
        select(WorkflowTask)
        .where(WorkflowTask.workflow_id == workflow_id)
        .order_by(WorkflowTask.started_at, WorkflowTask.id)
    )
    result = _workflow_summary(row)
    result.update(
        graph=row.graph,
        definition_snapshot=row.definition_snapshot,
        inputs=row.inputs,
        outputs=row.outputs,
        error=row.error,
        tasks=[_task_response(task) for task in tasks],
        participating_agents=[
            {"id": session_id, "title": title, "agent": agent}
            for session_id, title, agent in db.execute(
                select(AgentSession.id, AgentSession.title, AgentSession.agent)
                .join(WorkflowTask, WorkflowTask.session_id == AgentSession.id)
                .where(WorkflowTask.workflow_id == workflow_id)
                .distinct()
            )
        ],
        event_cursor=cursor,
    )
    return result


@router.get("/{workflow_id}/tasks", response_model=list[WorkflowTaskResponse])
def list_workflow_tasks(
    project_id: str,
    workflow_id: str,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_project(project_id, db)
    row = db.get(WorkflowExecution, workflow_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="Workflow execution not found")
    tasks = db.scalars(
        select(WorkflowTask)
        .where(WorkflowTask.workflow_id == workflow_id)
        .order_by(WorkflowTask.started_at, WorkflowTask.id)
    )
    return [_task_response(task) for task in tasks]


def _workflow_summary(row: WorkflowExecution) -> dict[str, Any]:
    status = row.status
    if (
        status == "running"
        and row.host_id == socket.gethostname()
        and row.process_id != os.getpid()
        and _aware(row.updated_at) < datetime.now(UTC) - _STALE_AFTER
    ):
        status = "stale"
    return {
        "id": row.id,
        "project_id": row.project_id,
        "name": row.name,
        "objective": row.objective,
        "status": status,
        "started_at": _iso(row.started_at),
        "completed_at": _iso(row.completed_at),
        "updated_at": _iso(row.updated_at),
        "process_id": row.process_id,
        "host_id": row.host_id,
    }


def _task_response(task: WorkflowTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "task_id": task.task_id,
        "namespace": task.namespace,
        "node_name": task.node_name,
        "status": task.status,
        "input": task.input,
        "output": task.output,
        "error": task.error,
        "session_id": task.session_id,
        "turn_id": task.turn_id,
        "started_at": _iso(task.started_at),
        "completed_at": _iso(task.completed_at),
    }


def _iso(value: datetime | None) -> str | None:
    return _aware(value).isoformat() if value is not None else None


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime.min.replace(tzinfo=UTC)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value
