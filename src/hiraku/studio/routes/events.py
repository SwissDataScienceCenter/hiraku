"""Project event history and SSE routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api_dependencies import current_user, get_db, require_member
from ..api_events import stream_events
from ..database import Event, User

router = APIRouter(prefix="/api/v1/projects/{project_id}/events", tags=["events"])


@router.get("")
def list_events(
    project_id: str,
    after: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_member(project_id, db, user)
    rows = db.scalars(
        select(Event)
        .where(Event.project_id == project_id, Event.id > after)
        .order_by(Event.id)
        .limit(500)
    )
    return [
        {
            "id": row.id,
            "kind": row.kind,
            "payload": json.loads(row.payload_json),
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


@router.get("/stream")
def stream_project_events(
    project_id: str,
    request: Request,
    after: int = Query(default=0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    require_member(project_id, db, user)
    db.rollback()

    def read_after(cursor: int) -> list[tuple[int, dict[str, Any]]]:
        with request.app.state.sessions() as stream_db:
            rows = stream_db.scalars(
                select(Event)
                .where(Event.project_id == project_id, Event.id > cursor)
                .order_by(Event.id)
                .limit(100)
            )
            return [
                (
                    row.id,
                    {
                        "kind": row.kind,
                        "payload": json.loads(row.payload_json),
                        "created_at": row.created_at.isoformat(),
                    },
                )
                for row in rows
            ]

    return stream_events(request, after, read_after)
