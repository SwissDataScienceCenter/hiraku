"""Project event history and SSE routes."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...persistence.database import ProjectEvent
from ..dependencies import get_db, require_project
from ..responses import ProjectEventResponse

router = APIRouter(prefix="/api/v1/projects/{project_id}/events", tags=["events"])


def stream_events(
    request: Request,
    after: int,
    read_after: Callable[[int], list[tuple[int, dict[str, Any]]]],
    *,
    poll_interval: float = 2.0,
    heartbeat_interval: float = 15.0,
) -> StreamingResponse:
    """Stream persisted events using the HTTP server-sent events protocol."""
    header_cursor = request.headers.get("last-event-id", "0")
    try:
        header_cursor = int(header_cursor or 0)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid Last-Event-ID") from exc
    if header_cursor < 0:
        raise HTTPException(status_code=400, detail="Event cursor must be non-negative")
    cursor = max(after, header_cursor)

    async def events():
        current_cursor = cursor
        last_heartbeat = 0.0
        while not await request.is_disconnected():
            rows = await asyncio.to_thread(read_after, current_cursor)
            for event_id, data in rows:
                current_cursor = event_id
                yield f"id: {event_id}\ndata: {json.dumps(data)}\n\n"
            if rows:
                continue
            now = time.monotonic()
            if now - last_heartbeat >= heartbeat_interval:
                yield ": keep-alive\n\n"
                last_heartbeat = now
            await asyncio.sleep(poll_interval)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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
