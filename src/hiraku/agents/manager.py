"""Coordinate local ACP sessions."""

from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from ..persistence.database import AgentSession, ProjectRow
from .keeper import recover_keepers, start_keeper
from .registry import AgentRegistry
from .store import AgentStore

logger = logging.getLogger(__name__)


class AgentManager:
    def __init__(
        self,
        sessions: sessionmaker,
        database: Path,
        registry: AgentRegistry | None = None,
    ) -> None:
        self.sessions = sessions
        self.database = database
        self.registry = registry or AgentRegistry()
        self.store = AgentStore(sessions, registry=self.registry)

    def submit(self, session_id: str) -> None:
        with self.sessions() as db:
            session = db.get(AgentSession, session_id)
            if session is None:
                raise ValueError("Session not found")
            project = db.get(ProjectRow, session.project_id)
            if project is None:
                raise ValueError("Project not found")
            root = Path(project.root_path)
            agent = session.agent

        command = self.registry.resolve(agent)
        if command is None:
            raise RuntimeError(f"Agent {agent} is unavailable")

        if not self.store.claim_session(session_id):
            return

        try:
            start_keeper(
                database=self.database,
                root=root,
                session_id=session_id,
                agent=agent,
                command=command,
            )

        except Exception as exc:
            self.store.status(session_id, "failed")
            self.store.event(
                session_id,
                "error",
                {"message": str(exc)},
            )
            logger.exception(
                "Failed to start session %s",
                session_id,
            )
            raise

    def recover(self) -> None:
        recover_keepers(
            store=self.store,
            database=self.database,
            registry=self.registry,
        )

        with self.sessions() as db:
            queued = list(
                db.scalars(
                    select(AgentSession.id).where(AgentSession.status == "queued")
                )
            )

        for session_id in queued:
            try:
                self.submit(session_id)
            except Exception:
                logger.exception(
                    "Could not recover session %s",
                    session_id,
                )
