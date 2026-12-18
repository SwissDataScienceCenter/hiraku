"""Project event history and SSE routes."""

from __future__ import annotations

import asyncio
from typing import Any

from ag_ui.core import CustomEvent, RunAgentInput, RunStartedEvent
from ag_ui.encoder import EventEncoder
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...persistence.database import ProjectEvent
from ..dependencies import get_db, require_project
from ..responses import ProjectEventResponse

router = APIRouter(prefix="/api/v1/projects/{project_id}/events", tags=["events"])


@router.post(
    "/agui",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
def stream_project_agui(
    project_id: str,
    body: RunAgentInput,
    request: Request,
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Stream durable project notifications using the AG-UI event protocol."""
    require_project(project_id, db)
    if body.thread_id != project_id:
        raise HTTPException(status_code=400, detail="Invalid project thread ID")
    state = body.state if isinstance(body.state, dict) else {}
    try:
        cursor = max(0, int(state.get("after", 0)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400, detail="Invalid project event cursor"
        ) from exc
    db.rollback()

    def read_after(after: int) -> list[tuple[int, dict[str, Any]]]:
        with request.app.state.sessions() as stream_db:
            rows = stream_db.scalars(
                select(ProjectEvent)
                .where(ProjectEvent.project_id == project_id, ProjectEvent.id > after)
                .order_by(ProjectEvent.id)
                .limit(100)
            )
            return [
                (
                    row.id,
                    {
                        "id": row.id,
                        "source": "project",
                        "kind": row.kind,
                        "payload": row.payload,
                        "created_at": row.created_at.isoformat(),
                    },
                )
                for row in rows
            ]

    async def stream():
        encoder = EventEncoder()
        yield encoder.encode(
            RunStartedEvent(thread_id=body.thread_id, run_id=body.run_id)
        )
        current = cursor
        while not await request.is_disconnected():
            rows = await asyncio.to_thread(read_after, current)
            if not rows:
                yield ": keep-alive\n\n"
                await asyncio.sleep(
                    getattr(request.app.state, "project_event_poll_interval", 2.0)
                )
                continue
            for event_id, event in rows:
                current = event_id
                yield encoder.encode(
                    CustomEvent(
                        name="hiraku.project_event",
                        value=event,
                        metadata={"projectId": project_id, "cursor": event_id},
                    )
                )

    return StreamingResponse(
        stream(),
        media_type=EventEncoder().get_content_type(),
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
