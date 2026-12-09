"""SQLite operations shared by Studio and detached ACP keepers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.orm import sessionmaker

from ..api_events import add_project_event, add_session_event, lock_session_events
from ..database import AgentSession, Chat, ChatMessage, ProjectRow, SessionEvent


class AgentStore:
    """Small database interface used directly by detached keeper processes."""

    def __init__(self, sessions: sessionmaker) -> None:
        self.sessions = sessions

    def inbox(self, session_id: str, after: int) -> list[dict[str, Any]]:
        with self.sessions() as db:
            rows = db.scalars(
                select(SessionEvent)
                .where(
                    SessionEvent.session_id == session_id,
                    SessionEvent.source == "user",
                    SessionEvent.id > after,
                )
                .order_by(SessionEvent.id)
                .limit(100)
            )
            return [
                {
                    "id": row.id,
                    "kind": row.kind,
                    "payload": json.loads(row.payload_json),
                }
                for row in rows
            ]

    def event(
        self,
        session_id: str,
        kind: str,
        payload: dict[str, Any],
        delivery_id: str | None = None,
    ) -> None:
        with self.sessions() as db:
            if db.get(AgentSession, session_id) is None:
                return
            add_session_event(db, session_id, "agent", kind, payload, delivery_id)
            db.commit()

    def status(
        self,
        session_id: str,
        status: str,
        native_session_id: str | None = None,
        worktree_path: str | None = None,
    ) -> None:
        with self.sessions() as db:
            session = db.get(AgentSession, session_id)
            if session is None:
                return
            lock_session_events(db, session_id)
            db.refresh(session)
            transitions = {
                "queued": {"starting", "failed", "cancelled", "interrupted"},
                "starting": {"active", "failed", "cancelled", "interrupted"},
                "active": {"active", "completed", "failed", "cancelled", "interrupted"},
                "cancel_requested": {"active", "cancelled", "failed", "interrupted"},
            }
            if status not in transitions.get(session.status, set()):
                return
            session.status = status
            session.native_session_id = native_session_id or session.native_session_id
            session.worktree_path = worktree_path or session.worktree_path
            session.updated_at = datetime.now(UTC)
            chat = db.get(Chat, session.chat_id) if session.chat_id else None
            if (
                chat
                and not chat.objective
                and status in {"completed", "failed", "cancelled", "interrupted"}
            ):
                db.execute(
                    delete(SessionEvent).where(SessionEvent.session_id == session.id)
                )
                db.delete(session)
                db.delete(chat)
                add_project_event(
                    db, chat.project_id, "chat.deleted", {"chat_id": chat.id}
                )
            else:
                add_project_event(
                    db,
                    session.project_id,
                    "session.updated",
                    {"session_id": session.id, "status": status},
                )
            db.commit()

    def claim_session(self, session_id: str) -> bool:
        with self.sessions.begin() as db:
            result = db.execute(
                update(AgentSession)
                .where(
                    AgentSession.id == session_id,
                    AgentSession.status == "queued",
                )
                .values(status="starting")
            )

            return result.rowcount == 1

    def chat_message(self, session_id: str, content: str, delivery_id: str) -> None:
        with self.sessions() as db:
            session = db.get(AgentSession, session_id)
            if session is None or session.chat_id is None:
                return
            lock_session_events(db, session_id)
            existing = db.scalar(
                select(SessionEvent).where(
                    SessionEvent.session_id == session_id,
                    SessionEvent.delivery_id == delivery_id,
                )
            )
            if existing:
                if existing.kind != "assistant_message" or content != json.loads(
                    existing.payload_json
                ).get("content"):
                    raise ValueError("Delivery ID was already used")
                return
            message = ChatMessage(
                id=str(uuid4()),
                chat_id=session.chat_id,
                role="assistant",
                content=content,
                session_id=session_id,
            )
            db.add(message)
            add_session_event(
                db,
                session_id,
                "agent",
                "assistant_message",
                {"content": content, "message_id": message.id},
                delivery_id,
            )
            chat = db.get(Chat, session.chat_id)
            if chat:
                chat.updated_at = datetime.now(UTC)
            db.commit()

    def active_sessions(self, project_id: str) -> list[dict[str, Any]]:
        with self.sessions() as db:
            rows = db.scalars(
                select(AgentSession).where(
                    AgentSession.project_id == project_id,
                    AgentSession.status.in_(["starting", "active", "cancel_requested"]),
                )
            )
            return [
                {
                    "id": row.id,
                    "agent": row.agent,
                    "status": row.status,
                    "native_session_id": row.native_session_id,
                    "worktree_path": row.worktree_path,
                }
                for row in rows
            ]

    def create_child(
        self, parent_session_id: str, agent: str, task: str
    ) -> dict[str, str]:
        with self.sessions() as db:
            parent = db.get(AgentSession, parent_session_id)
            if parent is None or parent.chat_id is None:
                raise ValueError("Parent session is not attached to a chat")
            if parent.status not in {"starting", "active"}:
                raise ValueError("Parent session is not active")
            from .registry import AgentRegistry

            if AgentRegistry().resolve(agent) is None:
                raise ValueError(f"ACP agent {agent!r} is not available")
            project = db.get(ProjectRow, parent.project_id)
            if project is None:
                raise ValueError("Parent project was not found")
            enabled_agents = {
                "opencode": True,
                **json.loads(project.agent_settings_json or "{}"),
            }
            if not enabled_agents.get(agent, False):
                raise ValueError(f"ACP agent {agent!r} is disabled for this project")
            child = AgentSession(
                id=str(uuid4()),
                project_id=parent.project_id,
                owner_id=parent.owner_id,
                chat_id=parent.chat_id,
                parent_session_id=parent.id,
                task=task,
                agent=agent,
                status="queued",
            )
            db.add(child)
            add_session_event(
                db,
                child.id,
                "user",
                "prompt",
                {"text": task, "client_id": str(uuid4())},
            )
            add_project_event(
                db,
                parent.project_id,
                "session.queued",
                {"session_id": child.id, "chat_id": parent.chat_id},
            )
            db.commit()
            return {"id": child.id, "project_root": project.root_path}
