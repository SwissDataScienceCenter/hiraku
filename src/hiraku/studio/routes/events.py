"""Project event history and SSE routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api_dependencies import get_db, require_project
from ..api_events import stream_events
from ..api_responses import ProjectEventResponse
from ..database import ProjectEvent

router = APIRouter(prefix="/api/v1/projects/{project_id}/events", tags=["events"])


@router.get("", response_model=list[ProjectEventResponse])
def list_events(
    project_id: str,
    after: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[ProjectEventResponse]:
    require_project(project_id, db)
    rows = db.scalars(
        select(ProjectEvent)
        .where(ProjectEvent.project_id == project_id, ProjectEvent.id > after)
        .order_by(ProjectEvent.id)
        .limit(500)
    )
    return [
        {
            "id": row.id,
            "kind": row.kind,
            "payload": row.payload,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


@router.get(
    "/stream",
    responses={200: {"content": {"text/event-stream": {}}}},
    response_class=StreamingResponse,
)
def stream_project_events(
    project_id: str,
    request: Request,
    after: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    require_project(project_id, db)
    db.rollback()

    def read_after(cursor: int) -> list[tuple[int, dict[str, Any]]]:
        with request.app.state.sessions() as stream_db:
            rows = stream_db.scalars(
                select(ProjectEvent)
                .where(ProjectEvent.project_id == project_id, ProjectEvent.id > cursor)
                .order_by(ProjectEvent.id)
                .limit(100)
            )
            return [
                (
                    row.id,
                    {
                        "kind": row.kind,
                        "payload": row.payload,
                        "created_at": row.created_at.isoformat(),
                    },
                )
                for row in rows
            ]

    return stream_events(request, after, read_after)
