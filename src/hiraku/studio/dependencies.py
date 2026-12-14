"""Shared database dependencies and local project boundary checks."""

from __future__ import annotations

from collections.abc import Generator

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from ..persistence.database import ProjectRow


def get_db(request: Request) -> Generator[Session, None, None]:
    with request.app.state.sessions() as db:
        yield db


def require_project(project_id: str, db: Session) -> ProjectRow:
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project
