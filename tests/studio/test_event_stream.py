"""AG-UI transport over Hiraku's durable project and session event journals."""

from __future__ import annotations

import asyncio
import json

from ag_ui.core import RunAgentInput
from sqlalchemy import create_engine, select

from hiraku.persistence.database import (
    AgentSession,
    Base,
    Message,
    ProjectEvent,
    ProjectRow,
    SessionCommand,
    SessionEvent,
)
from hiraku.studio.routes.events import stream_project_agui
from hiraku.studio.routes.sessions import (
    connect_agui_session,
    get_agui_session_thread,
)
from hiraku.studio.server import create_app


class Request:
    def __init__(self, app):
        self.app = app
        self.checks = 0

    async def is_disconnected(self):
        self.checks += 1
        return self.checks > 1


def _app(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite'}")
    Base.metadata.create_all(engine)
    app = create_app(engine=engine)
    with app.state.sessions() as db:
        db.add(ProjectRow(id="project", name="Test", root_path=str(tmp_path)))
        db.commit()
    return app, engine


def _events(frames):
    return [
        json.loads(frame[6:])
        for frame in frames
        if isinstance(frame, str) and frame.startswith("data: ")
    ]


def test_project_notifications_use_agui_custom_events_and_drain_backlog(tmp_path):
    app, engine = _app(tmp_path)
    try:
        with app.state.sessions() as db:
            db.add(
                ProjectEvent(
                    project_id="project",
                    kind="job.updated",
                    payload={"job_id": "job-1", "state": "completed"},
                )
            )
            db.commit()
            response = stream_project_agui(
                "project",
                RunAgentInput(thread_id="project", run_id="run-1", messages=[]),
                Request(app),
                db,
            )
            frames = asyncio.run(_collect(response.body_iterator))

        events = _events(frames)
        assert events[0]["type"] == "RUN_STARTED"
        custom = next(event for event in events if event["type"] == "CUSTOM")
        assert custom["name"] == "hiraku.project_event"
        assert custom["value"]["kind"] == "job.updated"
        assert custom["value"]["payload"] == {
            "job_id": "job-1",
            "state": "completed",
        }
    finally:
        engine.dispose()


def test_session_connection_replays_only_the_requested_durable_run(tmp_path):
    app, engine = _app(tmp_path)
    try:
        with app.state.sessions() as db:
            db.add(
                AgentSession(
                    id="session",
                    project_id="project",
                    agent="codex",
                    title="Existing session",
                    status="active",
                )
            )
            db.add(
                Message(
                    id="user-1",
                    session_id="session",
                    role="user",
                    content="Continue the analysis",
                    delivery_id="run-1",
                )
            )
            db.add(
                SessionEvent(
                    session_id="session",
                    source="user",
                    kind="prompt",
                    payload={"client_id": "run-1", "message_id": "user-1"},
                )
            )
            db.add(
                SessionEvent(
                    session_id="session",
                    source="agent",
                    kind="agent_message_chunk",
                    payload={
                        "client_id": "run-1",
                        "messageId": "assistant-1",
                        "content": {"type": "text", "text": "The result is"},
                    },
                )
            )
            db.add(
                SessionEvent(
                    session_id="session",
                    source="agent",
                    kind="prompt_complete",
                    payload={"client_id": "run-1"},
                )
            )
            db.commit()
            request = Request(app)
            request.app.state.session_event_poll_interval = 0.001
            response = connect_agui_session(
                "project",
                "session",
                request,
                run_id="run-1",
                db=db,
            )
            frames = asyncio.run(_collect(response.body_iterator))
            events = _events(frames)
            commands = list(
                db.scalars(
                    select(SessionCommand).where(
                        SessionCommand.session_id == "session",
                        SessionCommand.kind == "prompt",
                    )
                )
            )

        assert not commands
        assert events[0]["type"] == "RUN_STARTED"
        text = next(
            event for event in events if event["type"] == "TEXT_MESSAGE_CONTENT"
        )
        assert text["messageId"] == "assistant-1"
        assert text["delta"] == "The result is"
        assert events[-1]["type"] == "RUN_FINISHED"
    finally:
        engine.dispose()


def test_history_adapter_endpoint_uses_server_messages_and_active_command(tmp_path):
    app, engine = _app(tmp_path)
    try:
        with app.state.sessions() as db:
            db.add(
                AgentSession(
                    id="session",
                    project_id="project",
                    agent="codex",
                    title="Existing session",
                    status="active",
                )
            )
            db.add_all(
                [
                    Message(
                        id="user-1",
                        session_id="session",
                        role="user",
                        content="Analyze this",
                        delivery_id="run-1",
                    ),
                    Message(
                        id="assistant-partial",
                        session_id="session",
                        role="assistant",
                        content="Partial answer",
                        delivery_id="assistant:run-1",
                    ),
                    SessionCommand(
                        session_id="session",
                        kind="prompt",
                        payload={"text": "Analyze this"},
                        delivery_id="run-1",
                        status="running",
                    ),
                    SessionEvent(
                        session_id="session",
                        source="user",
                        kind="prompt",
                        payload={
                            "client_id": "run-1",
                            "message_id": "user-1",
                            "attachments": [
                                {
                                    "name": "sample.png",
                                    "content": [
                                        {
                                            "type": "image",
                                            "data": "aW1hZ2U=",
                                            "mime_type": "image/png",
                                        }
                                    ],
                                }
                            ],
                        },
                    ),
                ]
            )
            db.commit()
            thread = get_agui_session_thread("project", "session", db)

        assert thread == {
            "id": "session",
            "messages": [
                {
                    "id": "user-1",
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Analyze this"},
                        {
                            "type": "image",
                            "source": {
                                "type": "data",
                                "value": "aW1hZ2U=",
                                "mimeType": "image/png",
                            },
                            "metadata": {"filename": "sample.png"},
                        },
                    ],
                }
            ],
            "running": True,
            "runId": "run-1",
        }
    finally:
        engine.dispose()


async def _collect(iterator):
    return [frame async for frame in iterator]
