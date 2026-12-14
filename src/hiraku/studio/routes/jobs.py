"""Experiment job and leaderboard routes."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...persistence.database import JobRow, ProjectRow
from ...persistence.events import add_project_event
from ...project import Project
from ...tracking.base import Run
from ..dependencies import get_db, require_project
from ..responses import (
    JobResponse,
    LeaderboardResponse,
    OperationResponse,
    job_response,
)
from ..schemas import JobCreate

router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["jobs"])


@router.post(
    "/jobs",
    status_code=202,
    response_model=OperationResponse,
    response_model_exclude_none=True,
)
def submit_job(
    project_id: str,
    body: JobCreate,
    request: Request,
    db: Session = Depends(get_db),
) -> OperationResponse:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    from ...compute.runner import _executors

    if body.executor not in _executors():
        raise HTTPException(status_code=409, detail="Compute executor is unavailable")
    if (
        not body.command
        or not body.command[0]
        or any("\x00" in arg for arg in body.command)
    ):
        raise HTTPException(status_code=422, detail="Invalid command argv")
    root = Path(project.root_path).resolve()
    directory = Path(body.directory).expanduser().resolve() if body.directory else root
    if not directory.is_relative_to(root) or not directory.is_dir():
        raise HTTPException(
            status_code=422,
            detail="Job directory must be an existing directory inside the project",
        )
    payload = body.model_dump(mode="json")
    payload["directory"] = str(directory)
    job = JobRow(
        id=str(uuid4()),
        project_id=project_id,
        record_id=body.record_id,
        state="QUEUED",
        executor=body.executor,
        payload=payload,
    )
    db.add(job)
    add_project_event(db, project_id, "job.queued", {"job_id": job.id})
    db.commit()
    request.app.state.job_manager.submit(job.id)
    return {"id": job.id, "state": job.state}


@router.get("/jobs", response_model=list[JobResponse])
def list_jobs(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[JobResponse]:
    require_project(project_id, db)
    rows = db.scalars(
        select(JobRow)
        .where(JobRow.project_id == project_id)
        .order_by(JobRow.updated_at.desc())
    )
    return [job_response(row) for row in rows]


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(
    project_id: str,
    job_id: str,
    db: Session = Depends(get_db),
) -> JobResponse:
    require_project(project_id, db)
    row = db.get(JobRow, job_id)
    if row is None or row.project_id != project_id:
        raise HTTPException(status_code=404, detail="Job not found")
    return job_response(row)


@router.get("/leaderboards", response_model=list[LeaderboardResponse])
def list_leaderboards(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[LeaderboardResponse]:
    require_project(project_id, db)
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


@router.get("/leaderboards/{name}/runs", response_model=list[Run])
def list_runs(
    project_id: str,
    name: str,
    record_id: str | None = None,
    sort: str | None = None,
    ascending: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[Run]:
    require_project(project_id, db)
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
