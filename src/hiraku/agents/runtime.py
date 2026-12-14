"""Reusable application interface for durable ACP sessions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from ..persistence.database import (
    AgentSession,
    Message,
    ProjectRow,
    SessionCommand,
    SessionEvent,
)
from ..persistence.events import add_project_event, add_session_event
from .manager import AgentManager


@dataclass(frozen=True)
class SessionHandle:
    id: str


@dataclass(frozen=True)
class TurnResult:
    session_id: str
    client_id: str
    response: str
    status: str
    stop_reason: str | None

    @property
    def outcome(self) -> str:
        """Agent turn outcome, separate from command delivery status."""
        if self.status in {"failed", "interrupted", "cancelled"}:
            return self.status
        return {
            "end_turn": "completed",
            "cancelled": "cancelled",
            "refusal": "refused",
            "max_tokens": "limit_exceeded",
            "max_turn_requests": "limit_exceeded",
        }.get(self.stop_reason, "unknown")


class AgentSessions:
    """Async session operations shared by Studio, CLI, and application code."""

    def __init__(self, manager: AgentManager, *, poll_interval: float = 0.1) -> None:
        self.manager = manager
        self.store = manager.store
        self.sessions = manager.sessions
        self.poll_interval = poll_interval

    async def create(
        self,
        *,
        project_id: str,
        agent: str,
        title: str,
        idempotency_key: str,
    ) -> SessionHandle:
        return await asyncio.to_thread(
            self._create, project_id, agent, title, idempotency_key
        )

    def _create(
        self, project_id: str, agent: str, title: str, idempotency_key: str
    ) -> SessionHandle:
        with self.sessions() as db:
            existing = db.scalar(
                select(AgentSession).where(
                    AgentSession.project_id == project_id,
                    AgentSession.idempotency_key == idempotency_key,
                )
            )
            if existing is not None:
                return SessionHandle(existing.id)
            project = db.get(ProjectRow, project_id)
            if project is None:
                raise ValueError("Project not found")
            enabled = project.agent_settings.get(agent)

        if self.manager.registry.resolve(agent) is None:
            raise ValueError(f"ACP agent {agent!r} is unavailable")
        if enabled is False or (
            enabled is None and not self.manager.registry.enabled_by_default(agent)
        ):
            raise ValueError(f"ACP agent {agent!r} is disabled")

        try:
            with self.sessions.begin() as db:
                existing = db.scalar(
                    select(AgentSession).where(
                        AgentSession.project_id == project_id,
                        AgentSession.idempotency_key == idempotency_key,
                    )
                )
                if existing is not None:
                    return SessionHandle(existing.id)
                project = db.get(ProjectRow, project_id)
                if project is None:
                    raise ValueError("Project not found")
                enabled = project.agent_settings.get(agent)
                if enabled is False or (
                    enabled is None
                    and not self.manager.registry.enabled_by_default(agent)
                ):
                    raise ValueError(f"ACP agent {agent!r} is disabled")
                session_id = str(uuid4())
                db.add(
                    AgentSession(
                        id=session_id,
                        project_id=project_id,
                        agent=agent,
                        title=title,
                        status="queued",
                        idempotency_key=idempotency_key,
                    )
                )
                add_project_event(
                    db, project_id, "session.queued", {"session_id": session_id}
                )
        except IntegrityError:
            with self.sessions() as db:
                existing = db.scalar(
                    select(AgentSession.id).where(
                        AgentSession.project_id == project_id,
                        AgentSession.idempotency_key == idempotency_key,
                    )
                )
            if existing is None:
                raise
            return SessionHandle(existing)
        self.manager.submit(session_id)
        return SessionHandle(session_id)

    async def submit(self, *, session_id: str, text: str, client_id: str) -> str:
        message_id = await asyncio.to_thread(self._submit, session_id, text, client_id)
        return message_id

    def _submit(self, session_id: str, text: str, client_id: str) -> str:
        with self.sessions.begin() as db:
            session = db.get(AgentSession, session_id)
            if session is None:
                raise ValueError("Session not found")
            if session.status not in {"queued", "starting", "active"}:
                raise ValueError("Session is not active")
            message_id = str(uuid4())
            event = add_session_event(
                db,
                session_id,
                "user",
                "prompt",
                {"text": text, "client_id": client_id, "message_id": message_id},
                client_id,
            )
            message_id = event.payload.get("message_id", message_id)
            if (
                db.scalar(
                    select(Message).where(
                        Message.session_id == session_id,
                        Message.delivery_id == client_id,
                    )
                )
                is None
            ):
                db.add(
                    Message(
                        id=message_id,
                        session_id=session_id,
                        role="user",
                        content=text,
                        delivery_id=client_id,
                    )
                )
            if not session.objective:
                session.objective = text
        if session.status == "queued":
            self.manager.submit(session_id)
        return message_id

    async def wait_for_turn(
        self,
        *,
        session_id: str,
        client_id: str,
        timeout: float | None = None,
    ) -> TurnResult:
        async def wait() -> TurnResult:
            while True:
                result = await asyncio.to_thread(
                    self._turn_result, session_id, client_id
                )
                if result is not None:
                    return result
                await asyncio.sleep(self.poll_interval)

        if timeout is None:
            return await wait()
        async with asyncio.timeout(timeout):
            return await wait()

    def _turn_result(self, session_id: str, client_id: str) -> TurnResult | None:
        with self.sessions() as db:
            command = db.scalar(
                select(SessionCommand).where(
                    SessionCommand.session_id == session_id,
                    SessionCommand.delivery_id == client_id,
                )
            )
            if command is None:
                raise ValueError("Turn was not found")
            if command.status not in {
                "completed",
                "failed",
                "interrupted",
                "cancelled",
            }:
                return None
            messages = db.scalars(
                select(Message)
                .where(
                    Message.session_id == session_id,
                    Message.delivery_id == f"assistant:{client_id}",
                )
                .order_by(Message.created_at)
            )
            response = "\n".join(message.content for message in messages)
            completion = db.scalar(
                select(SessionEvent)
                .where(
                    SessionEvent.session_id == session_id,
                    SessionEvent.kind == "prompt_complete",
                    SessionEvent.payload["client_id"].as_string() == client_id,
                )
                .order_by(SessionEvent.id.desc())
            )
            stop_reason = completion.payload.get("stop_reason") if completion else None
            return TurnResult(
                session_id=session_id,
                client_id=client_id,
                response=response,
                status=command.status,
                stop_reason=stop_reason,
            )

    async def ask(
        self,
        *,
        session_id: str,
        text: str,
        client_id: str,
        timeout: float | None = None,
    ) -> TurnResult:
        await self.submit(session_id=session_id, text=text, client_id=client_id)
        return await self.wait_for_turn(
            session_id=session_id, client_id=client_id, timeout=timeout
        )

    async def inspect(self, session_id: str) -> dict[str, Any]:
        def read() -> dict[str, Any]:
            with self.sessions() as db:
                row = db.get(AgentSession, session_id)
                if row is None:
                    raise ValueError("Session not found")
                return {
                    "id": row.id,
                    "project_id": row.project_id,
                    "agent": row.agent,
                    "title": row.title,
                    "status": row.status,
                    "native_session_id": row.native_session_id,
                    "worktree_path": row.worktree_path,
                }

        return await asyncio.to_thread(read)

    async def recover(self) -> None:
        await asyncio.to_thread(self.manager.recover)

    async def cancel(self, session_id: str) -> str:
        def request_cancel() -> str:
            with self.sessions.begin() as db:
                session = db.get(AgentSession, session_id)
                if session is None:
                    raise ValueError("Session not found")
                if session.status == "queued":
                    session.status = "cancelled"
                    db.execute(
                        update(SessionCommand)
                        .where(
                            SessionCommand.session_id == session_id,
                            SessionCommand.status == "pending",
                        )
                        .values(status="cancelled")
                    )
                    add_project_event(
                        db,
                        session.project_id,
                        "session.updated",
                        {"session_id": session.id, "status": "cancelled"},
                    )
                    return "cancelled"
                elif session.status in {"starting", "active", "running"}:
                    add_session_event(db, session_id, "user", "cancel", {})
                    session.status = "cancel_requested"
                    session.updated_at = datetime.now(UTC)
                    return "cancel_requested"
                else:
                    raise ValueError("Session is not active")

        return await asyncio.to_thread(request_cancel)


if __name__ == "__main__":
    import asyncio
    from pathlib import Path
    from time import perf_counter
    from uuid import uuid4

    from sqlalchemy import select
    from sqlalchemy.orm import sessionmaker

    from ..persistence.database import ProjectRow, open_database

    async def main():
        engine = open_database()
        factory = sessionmaker(engine, expire_on_commit=False)

        manager = AgentManager(
            sessions=factory,
            database=Path(engine.url.database),
        )
        sessions = AgentSessions(manager)

        created = []

        async def create_agent(role):
            session = await sessions.create(
                project_id=project.id,
                agent="codex",
                title=role,
                idempotency_key=str(uuid4()),
            )
            created.append(session)

            print(f"[{role}] Created: {session.id}")
            return session

        async def ask(session, role, prompt):
            started = perf_counter()

            print(f"\n[{role}] Working...", flush=True)

            result = await asyncio.wait_for(
                sessions.ask(
                    session_id=session.id,
                    text=prompt,
                    client_id=str(uuid4()),
                ),
                timeout=300,
            )

            elapsed = perf_counter() - started

            print(f"\n{'=' * 60}")
            print(f"{role} | {elapsed:.2f}s")
            print(f"{'=' * 60}")
            print(result.response)
            print(f"\n{result.status} | {result.stop_reason}")

            if result.status != "completed":
                raise RuntimeError(f"{role} failed: {result.status}")

            return result.response

        try:
            with factory() as db:
                projects = db.scalars(select(ProjectRow)).all()

            if not projects:
                raise RuntimeError("No registered projects.")

            for i, project in enumerate(projects):
                print(f"[{i}] {project.name}")

            project = projects[int(input("Select project: "))]

            objective = input("\nResearch objective: ").strip()

            # Create three independent Codex sessions.
            designer = await create_agent("Designer")
            reviewer = await create_agent("Reviewer")
            methodologist = await create_agent("Methodologist")

            started = perf_counter()

            # Phase 1: Generate a hypothesis.
            proposal = await ask(
                designer,
                "Designer",
                f"""
                You are a scientific hypothesis designer.

                Research objective:
                {objective}

                Inspect the Hiraku project, existing records,
                experiments and available evidence.

                Propose a novel, falsifiable hypothesis and
                an experiment to test it.

                Do not modify files or submit jobs.
                """,
            )

            # Phase 2: Independent parallel evaluations.
            review, methodology = await asyncio.gather(
                ask(
                    reviewer,
                    "Reviewer",
                    f"""
                    You are an independent scientific reviewer.

                    Critically evaluate this proposal:

                    {proposal}

                    Assess novelty, scientific validity,
                    assumptions and potential confounders.

                    Do not modify files or submit jobs.
                    """,
                ),
                ask(
                    methodologist,
                    "Methodologist",
                    f"""
                    You are an experimental methodologist.

                    Evaluate this proposal:

                    {proposal}

                    Assess experimental design, baselines,
                    metrics, reproducibility and feasibility.

                    Do not modify files or submit jobs.
                    """,
                ),
            )

            # Phase 3: Refine the original hypothesis.
            refined = await ask(
                designer,
                "Designer",
                f"""
                Refine your original proposal using these
                independent evaluations.

                SCIENTIFIC REVIEW:
                {review}

                METHODOLOGICAL REVIEW:
                {methodology}

                Return a final research proposal containing:
                - Hypothesis
                - Motivation
                - Experimental design
                - Baselines
                - Metrics
                - Success criteria
                - Limitations

                Do not execute the experiment yet.
                """,
            )

            elapsed = perf_counter() - started

            print("\n" + "=" * 60)
            print("FINAL RESEARCH PROPOSAL")
            print("=" * 60)
            print(refined)
            print(f"\nTotal workflow time: {elapsed:.2f}s")

        finally:
            await asyncio.gather(
                *(sessions.cancel(s.id) for s in created),
                return_exceptions=True,
            )
            engine.dispose()

    asyncio.run(main())
