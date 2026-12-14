"""Filesystem-backed research record routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.orm import Session

from ...errors import HirakuError
from ...persistence.database import ProjectRow
from ...persistence.events import add_project_event
from ...project import Project
from ...record import Record, Vault
from ..dependencies import get_db, require_project
from ..responses import RecordResponse, local_record_response, record_revision

router = APIRouter(prefix="/api/v1/projects/{project_id}/records", tags=["records"])
_EDITOR_ROLES = {"owner", "editor"}


@router.get("", response_model=list[RecordResponse])
def list_records(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[RecordResponse]:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    local = Project.discover(project.root_path)
    return [
        local_record_response(record, local.records_dir)
        for record in Vault(root=local.records_dir).list()
    ]


@router.get("/{record_id:path}", response_model=RecordResponse)
def get_record(
    project_id: str,
    record_id: str,
    response: Response,
    db: Session = Depends(get_db),
) -> RecordResponse:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        local = Project.discover(project.root_path)
        record = Vault(root=local.records_dir).load(record_id)
    except (HirakuError, OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Record not found") from exc
    response.headers["ETag"] = f'"{record_revision(local.records_dir, record.id)}"'
    return local_record_response(record, local.records_dir)


@router.put("/{record_id:path}", response_model=RecordResponse)
def write_record(
    project_id: str,
    record_id: str,
    body: dict[str, Any],
    response: Response,
    if_match: str | None = Header(default=None, alias="If-Match"),
    db: Session = Depends(get_db),
) -> RecordResponse:
    require_project(project_id, db)
    try:
        record = Record.model_validate({**body, "id": record_id})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    vault = Vault(root=Project.discover(project.root_path).records_dir)
    try:
        exists = vault.file_path(record_id).is_file()
        old_revision = record_revision(vault.root, record_id) if exists else None
        if exists and if_match != f'"{old_revision}"':
            raise HTTPException(status_code=412, detail="Record revision changed")
        if not exists and if_match is not None:
            raise HTTPException(status_code=412, detail="Record revision changed")
        vault.save(record, overwrite=exists)
    except HTTPException:
        raise
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    add_project_event(db, project_id, "record.updated", {"record_id": record_id})
    db.commit()
    records_dir = Project.discover(project.root_path).records_dir
    response.headers["ETag"] = f'"{record_revision(records_dir, record.id)}"'
    return local_record_response(record, records_dir)


@router.delete("/{record_id:path}", status_code=204)
def delete_record(
    project_id: str,
    record_id: str,
    if_match: str | None = Header(default=None, alias="If-Match"),
    db: Session = Depends(get_db),
) -> Response:
    require_project(project_id, db)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    vault = Vault(root=Project.discover(project.root_path).records_dir)
    try:
        revision = record_revision(vault.root, record_id)
    except (HirakuError, OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Record not found") from exc
    if if_match != f'"{revision}"':
        raise HTTPException(status_code=412, detail="Record revision changed")
    try:
        vault.delete(record_id)
    except (HirakuError, OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Record not found") from exc
    add_project_event(db, project_id, "record.deleted", {"record_id": record_id})
    db.commit()
    return Response(status_code=204)
