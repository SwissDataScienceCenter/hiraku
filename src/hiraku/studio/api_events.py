"""Durable Studio event writes and shared server-sent event streaming."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .database import AgentSession, ProjectEvent, SessionCommand, SessionEvent


def add_project_event(
    db: Session, project_id: str, kind: str, payload: dict[str, Any]
) -> None:
    db.add(ProjectEvent(project_id=project_id, kind=kind, payload=payload))


def lock_session_events(db: Session, session_id: str) -> None:
    # Serialize per-session inserts so an ID cursor cannot skip a late commit.
    db.execute(
        update(AgentSession)
        .where(AgentSession.id == session_id)
        .values(updated_at=datetime.now(UTC))
    )


def add_session_event(
    db: Session,
    session_id: str,
    source: str,
    kind: str,
    payload: dict[str, Any],
    delivery_id: str | None = None,
) -> SessionEvent:
    lock_session_events(db, session_id)
    if delivery_id:
        existing = db.scalar(
            select(SessionEvent).where(
                SessionEvent.session_id == session_id,
                SessionEvent.delivery_id == delivery_id,
            )
        )
        if existing:
            existing_payload = existing.payload
            comparable_payload = dict(payload)
            existing_comparable = dict(existing_payload)
            comparable_payload.pop("message_id", None)
            existing_comparable.pop("message_id", None)
            if (
                existing.source != source
                or existing.kind != kind
                or existing_comparable != comparable_payload
            ):
                raise HTTPException(
                    status_code=409, detail="Delivery ID was already used"
                )
            return existing
    event = SessionEvent(
        session_id=session_id,
        source=source,
        kind=kind,
        payload=payload,
        delivery_id=delivery_id,
    )
    db.add(event)
    if source == "user":
        db.add(
            SessionCommand(
                session_id=session_id,
                kind=kind,
                payload=payload,
                delivery_id=delivery_id or uuid4().hex,
            )
        )
    return event


def stream_events(
    request: Request,
    after: int,
    read_after: Callable[[int], list[tuple[int, dict[str, Any]]]],
) -> StreamingResponse:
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
        while not await request.is_disconnected():
            rows = await asyncio.to_thread(read_after, current_cursor)
            for event_id, data in rows:
                current_cursor = event_id
                yield f"id: {event_id}\ndata: {json.dumps(data)}\n\n"
            if not rows:
                yield ": keep-alive\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
