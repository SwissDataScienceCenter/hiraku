import asyncio

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from hiraku.agents.store import AgentStore
from hiraku.persistence.database import (
    AgentSession,
    Base,
    Message,
    ProjectRow,
    SessionCommand,
    SessionEvent,
)
from hiraku.persistence.events import add_session_event


def test_commands_are_idempotent_and_independent_of_event_history(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions.begin() as db:
        db.add(
            ProjectRow(
                id="project",
                name="Study",
                root_path=str(tmp_path),
            )
        )
        db.add(
            AgentSession(
                id="session", project_id="project", agent="codex", status="active"
            )
        )
        payload = {"text": "Run experiment", "client_id": "turn-1"}
        add_session_event(db, "session", "user", "prompt", payload, "turn-1")
        add_session_event(db, "session", "user", "prompt", payload, "turn-1")

    store = AgentStore(sessions)
    commands = store.inbox("session", 0)
    assert len(commands) == 1
    assert commands[0]["delivery_id"] == "turn-1"
    assert store.claim_command(commands[0]["id"])
    assert not store.claim_command(commands[0]["id"])

    with sessions() as db:
        assert len(list(db.scalars(select(SessionCommand)))) == 1
        assert len(list(db.scalars(select(SessionEvent)))) == 1
        command = db.get(SessionCommand, commands[0]["id"])
        assert command is not None and command.status == "running"


def test_programmatic_turn_wait_reads_without_consuming_events(tmp_path) -> None:
    from hiraku.agents.manager import AgentManager
    from hiraku.agents.runtime import AgentSessions

    engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions.begin() as db:
        db.add(ProjectRow(id="project", name="Study", root_path=str(tmp_path)))
        db.add(
            AgentSession(
                id="session", project_id="project", agent="codex", status="active"
            )
        )
        db.add(
            SessionCommand(
                session_id="session",
                kind="prompt",
                payload={"client_id": "turn-1"},
                delivery_id="turn-1",
                status="completed",
            )
        )
        db.add(
            Message(
                id="reply",
                session_id="session",
                role="assistant",
                content="Evidence reviewed.",
                delivery_id="assistant:turn-1",
            )
        )
        add_session_event(
            db,
            "session",
            "agent",
            "prompt_complete",
            {"client_id": "turn-1", "stop_reason": "end_turn"},
            "completion:turn-1",
        )
    manager = AgentManager(sessions, tmp_path / "studio.sqlite")
    runtime = AgentSessions(manager)
    result = asyncio.run(
        runtime.wait_for_turn(session_id="session", client_id="turn-1", timeout=1)
    )

    assert result.response == "Evidence reviewed."
    assert result.stop_reason == "end_turn"
    assert result.status == "completed"
    assert result.outcome == "completed"
    with sessions() as db:
        assert db.scalar(
            select(SessionEvent).where(SessionEvent.kind == "prompt_complete")
        )


@pytest.mark.parametrize(
    ("stop_reason", "outcome"),
    [
        ("end_turn", "completed"),
        ("cancelled", "cancelled"),
        ("refusal", "refused"),
        ("max_tokens", "limit_exceeded"),
        ("max_turn_requests", "limit_exceeded"),
        (None, "unknown"),
    ],
)
def test_turn_result_separates_delivery_from_agent_outcome(stop_reason, outcome):
    from hiraku.agents.runtime import TurnResult

    result = TurnResult("session", "turn", "partial reply", "completed", stop_reason)

    assert result.status == "completed"
    assert result.outcome == outcome
    assert result.response == "partial reply"


@pytest.mark.parametrize("status", ["failed", "interrupted", "cancelled"])
def test_turn_result_preserves_terminal_delivery_failures(status):
    from hiraku.agents.runtime import TurnResult

    result = TurnResult("session", "turn", "partial reply", status, "end_turn")

    assert result.outcome == status


def test_programmatic_create_and_submit_are_idempotent(tmp_path) -> None:
    from hiraku.agents.manager import AgentManager
    from hiraku.agents.runtime import AgentSessions

    engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions.begin() as db:
        db.add(
            ProjectRow(
                id="project",
                name="Study",
                root_path=str(tmp_path),
                agent_settings={"opencode": True},
            )
        )
    manager = AgentManager(sessions, tmp_path / "studio.sqlite")
    manager.registry.resolve = lambda _agent: ["acp-agent"]
    submitted = []
    manager.submit = submitted.append
    runtime = AgentSessions(manager)

    async def create_twice():
        return await asyncio.gather(
            runtime.create(
                project_id="project",
                agent="opencode",
                title="Experiment",
                idempotency_key="operation-1",
            ),
            runtime.create(
                project_id="project",
                agent="opencode",
                title="Experiment",
                idempotency_key="operation-1",
            ),
        )

    first, second = asyncio.run(create_twice())
    assert first.id == second.id
    assert submitted == [first.id]

    async def submit_twice() -> None:
        await runtime.submit(
            session_id=first.id, text="Design the test", client_id="turn-1"
        )
        await runtime.submit(
            session_id=first.id, text="Design the test", client_id="turn-1"
        )

    asyncio.run(submit_twice())
    with sessions() as db:
        assert len(list(db.scalars(select(SessionCommand)))) == 1
