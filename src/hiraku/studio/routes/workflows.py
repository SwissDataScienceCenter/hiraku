"""Read-only workflow execution history and topology."""

from __future__ import annotations

import os
import socket
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..api_dependencies import get_db, require_project
from ..api_responses import (
    WorkflowListResponse,
    WorkflowResponse,
    WorkflowTaskResponse,
)
from ..database import AgentSession, ProjectEvent, WorkflowExecution, WorkflowTask

router = APIRouter(prefix="/api/v1/projects/{project_id}/workflows", tags=["workflows"])
_STALE_AFTER = timedelta(seconds=45)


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
