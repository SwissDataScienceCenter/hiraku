"""SQLite operations shared by Studio and detached ACP keepers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import sessionmaker

from ..persistence.database import (
    AgentSession,
    Message,
    ProjectRow,
    SessionCommand,
    SessionEvent,
)
from ..persistence.events import (
    add_project_event,
    add_session_event,
    lock_session_events,
)
from .registry import AgentRegistry


class AgentStore:
    """Small database interface used directly by detached keeper processes."""

    def __init__(
        self, sessions: sessionmaker, *, registry: AgentRegistry | None = None
    ) -> None:
        self.sessions = sessions
        self.registry = registry or AgentRegistry()

    def inbox(self, session_id: str, after: int) -> list[dict[str, Any]]:
        with self.sessions() as db:
            rows = db.scalars(
                select(SessionCommand)
                .where(
                    SessionCommand.session_id == session_id,
                    SessionCommand.status == "pending",
                    SessionCommand.id > after,
                )
                .order_by(SessionCommand.id)
                .limit(100)
            )
            return [
                {
                    "id": row.id,
                    "kind": row.kind,
                    "payload": row.payload,
                    "delivery_id": row.delivery_id,
                }
                for row in rows
            ]

    def claim_command(self, command_id: int) -> bool:
        with self.sessions.begin() as db:
            changed = db.execute(
                update(SessionCommand)
                .where(
                    SessionCommand.id == command_id,
                    SessionCommand.status == "pending",
                )
                .values(status="running", updated_at=datetime.now(UTC))
            )
            return changed.rowcount == 1

    def finish_command(
        self, command_id: int, status: str, error: str | None = None
    ) -> None:
        if status not in {"completed", "failed", "interrupted", "cancelled"}:
            raise ValueError("Invalid command terminal status")
        with self.sessions.begin() as db:
            db.execute(
                update(SessionCommand)
                .where(
                    SessionCommand.id == command_id,
                    SessionCommand.status == "running",
                )
                .values(status=status, error=error, updated_at=datetime.now(UTC))
            )

    def runtime_state(self, session_id: str) -> dict[str, Any]:
        with self.sessions() as db:
            row = db.get(AgentSession, session_id)
            if row is None:
                raise ValueError("Session not found")
            return {
                "session_id": row.id,
                "agent": row.agent,
                "status": row.status,
                "native_session_id": row.native_session_id,
                "worktree_path": row.worktree_path,
                "inbox_after": row.inbox_cursor,
                "inflight_command_id": row.inflight_command_id,
                "pending_permissions": (row.pending_interactions or {}).get(
                    "permissions", []
                ),
                "pending_elicitations": (row.pending_interactions or {}).get(
                    "elicitations", []
                ),
                "recovery_attempts": row.recovery_attempts,
                "protocol_version": (row.pending_interactions or {}).get(
                    "protocol_version"
                ),
                "protocol_capabilities": (row.pending_interactions or {}).get(
                    "protocol_capabilities", {}
                ),
            }

    def update_runtime(self, session_id: str, state: dict[str, Any]) -> None:
        with self.sessions.begin() as db:
            row = db.get(AgentSession, session_id)
            if row is None:
                return
            for source, target in (
                ("native_session_id", "native_session_id"),
                ("worktree_path", "worktree_path"),
                ("inbox_after", "inbox_cursor"),
                ("inflight_command_id", "inflight_command_id"),
                ("recovery_attempts", "recovery_attempts"),
            ):
                if source in state:
                    setattr(row, target, state[source])
            if "pending_permissions" in state or "pending_elicitations" in state:
                current = dict(row.pending_interactions or {})
                current.update(
                    permissions=state.get("pending_permissions", []),
                    elicitations=state.get("pending_elicitations", []),
                )
                row.pending_interactions = current
            if "protocol_version" in state or "protocol_capabilities" in state:
                current = dict(row.pending_interactions or {})
                if "protocol_version" in state:
                    current["protocol_version"] = state["protocol_version"]
                if "protocol_capabilities" in state:
                    current["protocol_capabilities"] = state["protocol_capabilities"]
                row.pending_interactions = current

    def keeper(self, session_id: str, pid: int | None) -> None:
        with self.sessions.begin() as db:
            row = db.get(AgentSession, session_id)
            if row is not None:
                row.keeper_pid = pid
                row.keeper_started_at = datetime.now(UTC) if pid else None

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
            if status in {"completed", "failed", "cancelled", "interrupted"}:
                pending_status = {
                    "completed": "cancelled",
                    "failed": "failed",
                    "cancelled": "cancelled",
                    "interrupted": "interrupted",
                }[status]
                db.execute(
                    update(SessionCommand)
                    .where(
                        SessionCommand.session_id == session_id,
                        SessionCommand.status == "pending",
                    )
                    .values(
                        status=pending_status,
                        error="Session ended before command acknowledgement",
                        updated_at=datetime.now(UTC),
                    )
                )
                db.execute(
                    update(SessionCommand)
                    .where(
                        SessionCommand.session_id == session_id,
                        SessionCommand.status == "running",
                    )
                    .values(
                        status=(
                            "interrupted"
                            if status in {"failed", "interrupted"}
                            else pending_status
                        ),
                        error="Session ended while command outcome was uncertain",
                        updated_at=datetime.now(UTC),
                    )
                )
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

    def message(self, session_id: str, content: str, delivery_id: str) -> None:
        with self.sessions() as db:
            session = db.get(AgentSession, session_id)
            if session is None:
                return
            lock_session_events(db, session_id)
            existing = db.scalar(
                select(SessionEvent).where(
                    SessionEvent.session_id == session_id,
                    SessionEvent.delivery_id == delivery_id,
                )
            )
            if existing:
                if (
                    existing.kind != "assistant_message"
                    or content != existing.payload.get("content")
                ):
                    raise ValueError("Delivery ID was already used")
                return
            message = Message(
                id=str(uuid4()),
                session_id=session_id,
                role="assistant",
                content=content,
                delivery_id=delivery_id,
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
            session.updated_at = datetime.now(UTC)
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
            if parent is None:
                raise ValueError("Parent session was not found")
            if parent.status not in {"starting", "active"}:
                raise ValueError("Parent session is not active")
            if self.registry.resolve(agent) is None:
                raise ValueError(f"ACP agent {agent!r} is not available")
            project = db.get(ProjectRow, parent.project_id)
            if project is None:
                raise ValueError("Parent project was not found")
            if not project.agent_settings.get(
                agent, self.registry.enabled_by_default(agent)
            ):
                raise ValueError(f"ACP agent {agent!r} is disabled for this project")
            child = AgentSession(
                id=str(uuid4()),
                project_id=parent.project_id,
                parent_session_id=parent.id,
                title=task[:200],
                objective=task,
                agent=agent,
                status="queued",
            )
            db.add(child)
            delivery_id = str(uuid4())
            db.add(
                Message(
                    id=delivery_id,
                    session_id=child.id,
                    role="user",
                    content=task,
                    delivery_id=delivery_id,
                )
            )
            add_session_event(
                db,
                child.id,
                "user",
                "prompt",
                {"text": task, "client_id": delivery_id, "message_id": delivery_id},
                delivery_id=delivery_id,
            )
            add_project_event(
                db,
                parent.project_id,
                "session.queued",
                {"session_id": child.id},
            )
            db.commit()
            return {"id": child.id, "project_root": project.root_path}
