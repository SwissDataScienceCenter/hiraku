"""Database event writes shared by Hiraku runtime capabilities."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..errors import EventConflictError
from .database import AgentSession, ProjectEvent, SessionCommand, SessionEvent


def add_project_event(
    db: Session, project_id: str, kind: str, payload: dict[str, Any]
) -> None:
    db.add(ProjectEvent(project_id=project_id, kind=kind, payload=payload))


def lock_session_events(db: Session, session_id: str) -> None:
    """Serialize per-session inserts so an ID cursor cannot skip a late commit."""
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
            if delivery_id.startswith("acp:v2:"):
                # Replay carries the same native notification but Hiraku's
                # correlation metadata can differ after a keeper restart.
                for field in (
                    "_hiraku",
                    "acp_session_id",
                    "hiraku_session_id",
                    "protocol_version",
                    "client_id",
                ):
                    comparable_payload.pop(field, None)
                    existing_comparable.pop(field, None)
            if (
                existing.source != source
                or existing.kind != kind
                or existing_comparable != comparable_payload
            ):
                raise EventConflictError("Delivery ID was already used")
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
