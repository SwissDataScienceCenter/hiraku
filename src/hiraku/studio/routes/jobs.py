"""Experiment job and leaderboard routes."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...project import Project
from ..api_dependencies import current_user, get_db, require_member
from ..api_events import add_project_event
from ..api_responses import job_response
from ..api_schemas import JobCreate
from ..database import JobRow, ProjectRow, User

_EDITOR_ROLES = {"owner", "editor"}
router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["jobs"])


@router.post("/jobs", status_code=202)
def submit_job(
    project_id: str,
    body: JobCreate,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_member(project_id, db, user, _EDITOR_ROLES)
    from ..runner import _executors

    if body.executor not in _executors():
        raise HTTPException(status_code=409, detail="Compute executor is unavailable")
    if (
        not body.command
        or not body.command[0]
        or any("\x00" in arg for arg in body.command)
    ):
        raise HTTPException(status_code=422, detail="Invalid command argv")
    job = JobRow(
        id=str(uuid4()),
        project_id=project_id,
        submitted_by=user.id,
        record_id=body.record_id,
        state="QUEUED",
        executor=body.executor,
        payload_json=body.model_dump_json(),
    )
    db.add(job)
    add_project_event(db, project_id, "job.queued", {"job_id": job.id})
    db.commit()
    request.app.state.job_manager.submit(job.id)
    return {"id": job.id, "state": job.state}


@router.get("/jobs")
def list_jobs(
    project_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_member(project_id, db, user)
    rows = db.scalars(
        select(JobRow)
        .where(JobRow.project_id == project_id)
        .order_by(JobRow.updated_at.desc())
    )
    return [job_response(row) for row in rows]


@router.get("/jobs/{job_id}")
def get_job(
    project_id: str,
    job_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_member(project_id, db, user)
    row = db.get(JobRow, job_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job_response(row)


@router.get("/leaderboards")
def list_leaderboards(
    project_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_member(project_id, db, user)
    row = db.get(ProjectRow, project_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Project not found")
    from ...tracking import Leaderboard

    project = Project.discover(row.root_path)
    result = []
    for name in Leaderboard.list(project):
        leaderboard = Leaderboard.load(project, name)
        result.append(
            {
                "name": name,
                "source_type": leaderboard.source.type,
                "metrics": [
                    metric.model_dump(mode="json") for metric in leaderboard.metrics
                ]
                if leaderboard.metrics is not None
                else None,
            }
        )
    return result


@router.get("/leaderboards/{name}/runs")
def list_runs(
    project_id: str,
    name: str,
    record_id: str | None = None,
    sort: str | None = None,
    ascending: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_member(project_id, db, user)
    project_row = db.get(ProjectRow, project_id)
    if project_row is None:
        raise HTTPException(status_code=404, detail="Project not found")
    from ...tracking import Leaderboard

    project = Project.discover(project_row.root_path)
    if name not in Leaderboard.list(project):
        raise HTTPException(status_code=404, detail="Leaderboard not found")
    return [
        run.model_dump(mode="json")
        for run in Leaderboard.load(project, name).list_runs(
            project,
            record_id=record_id,
            sort=sort,
            ascending=ascending if sort else None,
            limit=limit,
        )
    ]
