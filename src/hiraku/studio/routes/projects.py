"""Project discovery and registration routes."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...errors import HirakuError
from ...persistence.database import ProjectRow
from ...project import Project
from ..dependencies import get_db
from ..responses import ProjectResponse
from ..schemas import ProjectCreate

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.get("", response_model=list[ProjectResponse])
def list_projects(
    request: Request,
    db: Session = Depends(get_db),
) -> list[ProjectResponse]:
    rows = db.scalars(
        select(ProjectRow).order_by(
            (
                ProjectRow.root_path == request.app.state.studio_settings.project_path
            ).desc(),
            ProjectRow.created_at.desc(),
        )
    )
    return [
        {
            "id": project.id,
            "name": project.name,
            "path": project.root_path,
            "created_at": project.created_at.isoformat(),
        }
        for project in rows
    ]


@router.post(
    "",
    status_code=201,
    response_model=ProjectResponse,
    response_model_exclude_none=True,
)
def create_project(
    body: ProjectCreate,
    db: Session = Depends(get_db),
) -> ProjectResponse:
    root = Path(body.path).expanduser().resolve()
    if (root / "hiraku.yml").is_file():
        try:
            local = Project.load(root / "hiraku.yml")
        except (HirakuError, OSError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    elif body.initialize:
        try:
            local = Project.create(
                root,
                install_skill=body.install_skills,
                install_mcp=body.install_mcp,
            )
        except (HirakuError, OSError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    else:
        raise HTTPException(
            status_code=422,
            detail="Folder is not a Hiraku project; initialize it to continue",
        )
    existing = db.scalar(
        select(ProjectRow).where(ProjectRow.root_path == str(local.root))
    )
    if existing:
        if body.name:
            existing.name = body.name
            db.commit()
        return {
            "id": existing.id,
            "name": existing.name,
            "path": existing.root_path,
        }
    project = ProjectRow(
        id=str(uuid4()),
        name=body.name or local.root.name or str(local.root),
        root_path=str(local.root),
    )
    db.add(project)
    db.commit()
    return {
        "id": project.id,
        "name": project.name,
        "path": project.root_path,
    }
