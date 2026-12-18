"""End-to-end checks against a tiny agent served by the official ACP SDK."""

import asyncio
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from hiraku.agents.manager import AgentManager
from hiraku.agents.runtime import AgentSessions
from hiraku.agents.store import AgentStore
from hiraku.persistence.database import (
    AgentSession,
    Base,
    JobRow,
    Message,
    ProjectRow,
    SessionCommand,
    SessionEvent,
)
from hiraku.persistence.events import add_session_event
from hiraku.studio.server import create_app

MOCK_AGENT = Path(__file__).parents[1] / "fixtures" / "acp" / "mock_agent.py"
MOCK_AGENT_V2 = Path(__file__).parents[1] / "fixtures" / "acp" / "mock_agent_v2.py"


def _runtime(tmp_path, monkeypatch, *, restore_fail=False):
    root = tmp_path / "project"
    root.mkdir()
    (root / "hiraku.yml").write_text("name: Integration\n")
    subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(root), "config", "user.email", "test@example.com"], check=True
    )
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-m", "initial"],
        check=True,
        capture_output=True,
    )
    db_path = tmp_path / "studio.sqlite"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"timeout": 2})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions.begin() as db:
        db.add(
            ProjectRow(
                id="project",
                name="Integration",
                root_path=str(root),
                agent_settings={"codex": True},
            )
        )
    monkeypatch.setenv(
        "HIRAKU_STUDIO_CODEX_ACP_COMMAND",
        f"{shlex.quote(sys.executable)} {shlex.quote(str(MOCK_AGENT))}",
    )
    if restore_fail:
        monkeypatch.setenv("HIRAKU_MOCK_RESTORE_FAIL", "1")
    else:
        monkeypatch.delenv("HIRAKU_MOCK_RESTORE_FAIL", raising=False)
    manager = AgentManager(sessions, db_path)
    return AgentSessions(manager, poll_interval=0.05), sessions, engine, root


async def _wait_event(sessions, session_id, kind, timeout=8, predicate=None):
    async with asyncio.timeout(timeout):
        while True:
            with sessions() as db:
                event = db.scalar(
                    select(SessionEvent)
                    .where(
                        SessionEvent.session_id == session_id, SessionEvent.kind == kind
                    )
                    .order_by(SessionEvent.id.desc())
                )
                if event is not None and (predicate is None or predicate(event)):
                    return event
            await asyncio.sleep(0.05)


async def _create(runtime):
    return await runtime.create(
        project_id="project",
        agent="codex",
        title="Mock run",
        idempotency_key=f"create-{time.time_ns()}",
    )


async def _reply(sessions, session_id, kind, payload, delivery_id):
    with sessions.begin() as db:
        add_session_event(db, session_id, "user", kind, payload, delivery_id)


def _kill_keeper(sessions, session_id):
    with sessions() as db:
        pid = db.get(AgentSession, session_id).keeper_pid
    if pid and os.name != "nt":
        os.kill(pid, 9)


def test_detached_keeper_prompt_interactions_and_configuration(tmp_path, monkeypatch):
    async def run():
        runtime, sessions, engine, _root = _runtime(tmp_path, monkeypatch)
        session = await _create(runtime)
        try:
            first = await runtime.ask(
                session_id=session.id, text="hello", client_id="turn-1", timeout=10
            )
            assert (
                first.status == "completed" and "mock[careful]: hello" in first.response
            )
            with sessions() as db:
                capabilities = db.scalar(
                    select(SessionEvent).where(
                        SessionEvent.session_id == session.id,
                        SessionEvent.kind == "agent_capabilities",
                    )
                )
                assert capabilities is not None
                assert capabilities.payload["acp_session_id"] == "mock-native-session"
                assert capabilities.payload["protocol_version"] == 1
                assert capabilities.payload["capabilities"]["loadSession"] is True
                original_user_message = db.scalar(
                    select(Message).where(Message.delivery_id == "turn-1")
                )
                assert original_user_message is not None
                original_message_id = original_user_message.id
                assert (
                    db.scalar(
                        select(SessionCommand).where(
                            SessionCommand.delivery_id == "turn-1"
                        )
                    ).status
                    == "completed"
                )
                assert (
                    len(
                        list(
                            db.scalars(
                                select(Message).where(Message.delivery_id == "turn-1")
                            )
                        )
                    )
                    == 1
                )
                assert (
                    db.scalar(
                        select(Message).where(Message.delivery_id == "assistant:turn-1")
                    ).content
                    == first.response
                )
                assert db.scalar(
                    select(SessionEvent).where(
                        SessionEvent.kind == "agent_message_chunk"
                    )
                )
            assert (
                await runtime.submit(
                    session_id=session.id, text="hello", client_id="turn-1"
                )
                == original_message_id
            )

            # Change native configuration while a prompt is still running.
            await runtime.submit(
                session_id=session.id,
                text="slow-prompt",
                client_id="during-config",
            )
            await _wait_event(
                sessions,
                session.id,
                "agent_message_chunk",
                predicate=lambda event: (
                    event.payload.get("client_id") == "during-config"
                ),
            )
            await _reply(
                sessions,
                session.id,
                "config_option",
                {"config_id": "style", "value": "brief"},
                "config-1",
            )
            during_config = await runtime.wait_for_turn(
                session_id=session.id, client_id="during-config", timeout=10
            )
            assert during_config.status == "completed"
            async with asyncio.timeout(10):
                while True:
                    with sessions() as db:
                        config_command = db.scalar(
                            select(SessionCommand).where(
                                SessionCommand.delivery_id == "config-1"
                            )
                        )
                        if config_command and config_command.status == "completed":
                            break
                    await asyncio.sleep(0.05)
            second = await runtime.ask(
                session_id=session.id,
                text="after config",
                client_id="turn-2",
                timeout=10,
            )
            assert "mock[brief]: after config" in second.response

            # Multiple submitted turns are claimed once and serialized by the keeper.
            await asyncio.gather(
                runtime.submit(
                    session_id=session.id, text="parallel one", client_id="turn-a"
                ),
                runtime.submit(
                    session_id=session.id, text="parallel two", client_id="turn-b"
                ),
            )
            results = await asyncio.gather(
                *[
                    runtime.wait_for_turn(
                        session_id=session.id, client_id=client_id, timeout=10
                    )
                    for client_id in ("turn-a", "turn-b")
                ]
            )
            assert all(result.status == "completed" for result in results)

            # Select a native ACP permission option and check the agent receives it.
            await runtime.submit(
                session_id=session.id, text="permission", client_id="permission-turn"
            )
            permission = await _wait_event(sessions, session.id, "permission_request")
            assert {item["optionId"] for item in permission.payload["options"]} == {
                "allow",
                "reject",
            }
            permission_response = {
                "permission_id": permission.payload["permission_id"],
                "option_id": "allow",
            }
            await _reply(
                sessions,
                session.id,
                "permission_response",
                permission_response,
                "permission-answer",
            )
            await _reply(
                sessions,
                session.id,
                "permission_response",
                permission_response,
                "permission-answer",
            )
            allowed = await runtime.wait_for_turn(
                session_id=session.id, client_id="permission-turn", timeout=10
            )
            assert "allow" in allowed.response

            await runtime.submit(
                session_id=session.id, text="elicit", client_id="elicitation-turn"
            )
            elicitation = await _wait_event(sessions, session.id, "elicitation_request")
            response = {
                "elicitation_id": elicitation.payload["elicitation_id"],
                "action": "accept",
                "content": {"label": "sample"},
            }
            await _reply(
                sessions,
                session.id,
                "elicitation_response",
                response,
                "elicitation-answer",
            )
            await _reply(
                sessions,
                session.id,
                "elicitation_response",
                response,
                "elicitation-answer",
            )
            result = await runtime.wait_for_turn(
                session_id=session.id, client_id="elicitation-turn", timeout=10
            )
            assert "label" in result.response
            with sessions() as db:
                assert (
                    db.scalar(
                        select(SessionCommand).where(
                            SessionCommand.delivery_id == "elicitation-answer"
                        )
                    ).status
                    == "completed"
                )
        finally:
            with sessions() as db:
                row = db.get(AgentSession, session.id)
                active = row.status in {"starting", "active", "cancel_requested"}
            if active:
                await runtime.cancel(session.id)
            engine.dispose()

    asyncio.run(run())


def test_native_v2_detached_keeper_tracks_multiple_foreground_turns(
    tmp_path, monkeypatch
):
    async def run():
        runtime, sessions, engine, _root = _runtime(tmp_path, monkeypatch)
        monkeypatch.setenv(
            "HIRAKU_STUDIO_CODEX_ACP_COMMAND",
            f"{shlex.quote(sys.executable)} {shlex.quote(str(MOCK_AGENT_V2))}",
        )
        session = await _create(runtime)
        try:
            first = await runtime.ask(
                session_id=session.id, text="first", client_id="v2-first", timeout=10
            )
            second = await runtime.ask(
                session_id=session.id, text="second", client_id="v2-second", timeout=10
            )
            assert first.status == second.status == "completed"
            assert first.response == "mock-v2: first"
            assert second.response == "mock-v2: second"
            with sessions() as db:
                row = db.get(AgentSession, session.id)
                assert row.native_session_id == "mock-v2-session"
                protocol_event = db.scalar(
                    select(SessionEvent).where(
                        SessionEvent.session_id == session.id,
                        SessionEvent.kind == "agent_capabilities",
                    )
                )
                assert protocol_event.payload["protocol_version"] == 2
                completions = list(
                    db.scalars(
                        select(SessionEvent).where(
                            SessionEvent.session_id == session.id,
                            SessionEvent.kind == "prompt_complete",
                        )
                    )
                )
                assert len(completions) == 2
                assert all(event.payload["native_message_id"] for event in completions)
        finally:
            with sessions() as db:
                active = db.get(AgentSession, session.id).status in {
                    "starting",
                    "active",
                    "cancel_requested",
                }
            if active:
                await runtime.cancel(session.id)
            engine.dispose()

    asyncio.run(run())


def test_cancel_queued_prompt_does_not_execute_it(tmp_path, monkeypatch):
    async def run():
        runtime, sessions, engine, _root = _runtime(tmp_path, monkeypatch)
        session = await _create(runtime)
        try:
            await runtime.submit(
                session_id=session.id, text="permission", client_id="blocking"
            )
            permission = await _wait_event(sessions, session.id, "permission_request")
            await runtime.submit(
                session_id=session.id, text="must not run", client_id="queued"
            )
            await _reply(
                sessions,
                session.id,
                "cancel_prompt",
                {"client_id": "queued"},
                "cancel-queued",
            )
            async with asyncio.timeout(10):
                while True:
                    with sessions() as db:
                        command = db.scalar(
                            select(SessionCommand).where(
                                SessionCommand.delivery_id == "cancel-queued"
                            )
                        )
                        if command and command.status == "completed":
                            break
                    await asyncio.sleep(0.05)
            await _reply(
                sessions,
                session.id,
                "permission_response",
                {
                    "permission_id": permission.payload["permission_id"],
                    "option_id": "allow",
                },
                "unblock",
            )
            completion = await _wait_event(
                sessions,
                session.id,
                "prompt_complete",
                predicate=lambda event: event.payload.get("client_id") == "queued",
            )
            assert completion.payload["outcome"] == "cancelled"
            with sessions() as db:
                assert (
                    db.scalar(
                        select(Message).where(Message.delivery_id == "assistant:queued")
                    )
                    is None
                )
        finally:
            await runtime.cancel(session.id)
            engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize("restore_fail", [False, True])
def test_idle_keeper_recovery_uses_native_restore(tmp_path, monkeypatch, restore_fail):
    async def run():
        monkeypatch.setenv("HIRAKU_MOCK_REPLAY", "1")
        runtime, sessions, engine, _root = _runtime(
            tmp_path, monkeypatch, restore_fail=restore_fail
        )
        session = await _create(runtime)
        try:
            await _wait_event(sessions, session.id, "session_config_options")
            _kill_keeper(sessions, session.id)
            await asyncio.sleep(0.2)
            await runtime.recover()
            if restore_fail:
                async with asyncio.timeout(10):
                    while (await runtime.inspect(session.id))["status"] not in {
                        "interrupted",
                        "failed",
                    }:
                        await asyncio.sleep(0.05)
                assert (await runtime.inspect(session.id))["status"] == "interrupted"
            else:
                result = await runtime.ask(
                    session_id=session.id,
                    text="restored",
                    client_id="after-restore",
                    timeout=10,
                )
                assert result.status == "completed"
                assert result.response.endswith("restored")
            with sessions() as db:
                row = db.get(AgentSession, session.id)
                assert row.recovery_attempts == 1
                assert row.native_session_id == "mock-native-session"
                messages = db.scalars(
                    select(SessionEvent).where(
                        SessionEvent.session_id == session.id,
                        SessionEvent.kind == "agent_message_chunk",
                    )
                )
                assert all(
                    item.payload.get("content", {}).get("text") != "historical replay"
                    for item in messages
                )
        finally:
            with sessions() as db:
                row = db.get(AgentSession, session.id)
                active = row.status in {"starting", "active", "cancel_requested"}
            if active:
                await runtime.cancel(session.id)
            engine.dispose()

    asyncio.run(run())


def test_cancel_pending_permission_and_independent_job(tmp_path, monkeypatch):
    async def run():
        runtime, sessions, engine, _root = _runtime(tmp_path, monkeypatch)
        session = await _create(runtime)
        try:
            with sessions.begin() as db:
                db.add(
                    JobRow(
                        id="independent-job",
                        project_id="project",
                        session_id=session.id,
                        state="RUNNING",
                    )
                )
            await runtime.submit(
                session_id=session.id, text="permission", client_id="cancel-permission"
            )
            await _wait_event(sessions, session.id, "permission_request")
            await runtime.cancel(session.id)
            async with asyncio.timeout(10):
                while (await runtime.inspect(session.id))["status"] != "cancelled":
                    await asyncio.sleep(0.05)
            with sessions() as db:
                command = db.scalar(
                    select(SessionCommand).where(
                        SessionCommand.delivery_id == "cancel-permission"
                    )
                )
                assert command.status in {"cancelled", "interrupted"}
                assert db.get(JobRow, "independent-job").state == "RUNNING"
        finally:
            engine.dispose()

    asyncio.run(run())


def test_restart_reconnects_to_keeper_and_active_crash_is_not_replayed(
    tmp_path, monkeypatch
):
    async def run():
        runtime, sessions, engine, _root = _runtime(tmp_path, monkeypatch)
        session = await _create(runtime)
        try:
            await runtime.submit(
                session_id=session.id, text="wait-forever", client_id="uncertain-turn"
            )
            await _wait_event(sessions, session.id, "agent_message_chunk")

            # App startup sees the live keeper and does not spawn another.
            with sessions() as db:
                original_pid = db.get(AgentSession, session.id).keeper_pid
            app = create_app(engine=engine)
            with TestClient(app):
                restarted = app.state.agent_sessions
                assert (
                    await asyncio.to_thread(app.state.agent_manager.recover)
                ) is None
                assert (await restarted.inspect(session.id))["status"] == "active"
                with sessions() as db:
                    assert db.get(AgentSession, session.id).keeper_pid == original_pid

            _kill_keeper(sessions, session.id)
            await asyncio.sleep(0.2)
            await restarted.recover()
            async with asyncio.timeout(10):
                while (await restarted.inspect(session.id))["status"] != "interrupted":
                    await asyncio.sleep(0.05)
            with sessions() as db:
                command = db.scalar(
                    select(SessionCommand).where(
                        SessionCommand.delivery_id == "uncertain-turn"
                    )
                )
                assert command.status == "interrupted"
                assert (
                    db.scalar(
                        select(Message).where(
                            Message.delivery_id == "assistant:uncertain-turn"
                        )
                    )
                    is None
                )
                assert (
                    db.scalar(
                        select(SessionEvent).where(
                            SessionEvent.kind == "prompt_complete"
                        )
                    )
                    is None
                )
        finally:
            engine.dispose()

    asyncio.run(run())


def test_agent_subprocess_crash_marks_turn_failed(tmp_path, monkeypatch):
    async def run():
        runtime, sessions, engine, _root = _runtime(tmp_path, monkeypatch)
        session = await _create(runtime)
        try:
            result = await runtime.ask(
                session_id=session.id,
                text="crash-agent",
                client_id="crash-turn",
                timeout=10,
            )
            assert result.status in {"failed", "interrupted"}
            async with asyncio.timeout(5):
                while (await runtime.inspect(session.id))["status"] not in {
                    "failed",
                    "interrupted",
                }:
                    await asyncio.sleep(0.05)
            with sessions() as db:
                assert db.get(AgentSession, session.id).status in {
                    "failed",
                    "interrupted",
                }
                assert db.scalar(
                    select(SessionCommand).where(
                        SessionCommand.delivery_id == "crash-turn"
                    )
                ).status in {"failed", "interrupted"}
        finally:
            engine.dispose()

    asyncio.run(run())


def test_sqlite_lock_contention_retries_after_writer_releases(tmp_path, monkeypatch):
    _runtime_service, sessions, engine, _root = _runtime(tmp_path, monkeypatch)
    with sessions.begin() as db:
        db.add(
            AgentSession(
                id="lock-session",
                project_id="project",
                agent="codex",
                status="active",
            )
        )
    locked = threading.Event()
    release = threading.Event()

    def hold_write_lock():
        connection = engine.raw_connection()
        try:
            connection.cursor().execute("BEGIN EXCLUSIVE")
            locked.set()
            assert release.wait(3)
            connection.rollback()
        finally:
            connection.close()

    holder = threading.Thread(target=hold_write_lock)
    holder.start()
    try:
        assert locked.wait(2)
        store = AgentStore(sessions)
        writer = threading.Thread(
            target=store.event,
            args=("lock-session", "lock_test", {"retained": True}),
        )
        writer.start()
        time.sleep(0.2)
        release.set()
        writer.join(3)
        assert not writer.is_alive()
        with sessions() as db:
            assert db.scalar(
                select(SessionEvent).where(SessionEvent.kind == "lock_test")
            ).payload == {"retained": True}
    finally:
        release.set()
        holder.join(3)
        engine.dispose()
