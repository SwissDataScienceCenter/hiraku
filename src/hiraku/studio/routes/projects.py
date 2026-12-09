"""Project discovery and registration routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...errors import HirakuError
from ...project import Project
from ..api_dependencies import current_user, get_db
from ..api_schemas import ProjectCreate
from ..database import Membership, ProjectRow, User

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.get("")
def list_projects(
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.execute(
        select(ProjectRow, Membership.role)
        .join(Membership, Membership.project_id == ProjectRow.id)
        .where(Membership.user_id == user.id)
        .order_by(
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
            "role": role,
            "created_at": project.created_at.isoformat(),
        }
        for project, role in rows
    ]


@router.post("", status_code=201)
def create_project(
    body: ProjectCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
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
            "role": "owner",
        }
    project = ProjectRow(
        id=str(uuid4()),
        name=body.name or local.root.name or str(local.root),
        root_path=str(local.root),
        created_by=user.id,
    )
    db.add(project)
    db.flush()
    db.add(Membership(project_id=project.id, user_id=user.id, role="owner"))
    db.commit()
    return {
        "id": project.id,
        "name": project.name,
        "path": project.root_path,
        "role": "owner",
    }
