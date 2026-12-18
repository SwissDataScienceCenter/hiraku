from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select

from hiraku.persistence.database import (
    AgentSession,
    JobRow,
    Message,
    ProjectRow,
    SessionCommand,
    SessionEvent,
)
from hiraku.studio.routes.sessions import (
    answer_elicitation,
    create_agent_session,
    decide_permission,
    delete_agent_session,
    get_agent_session,
    list_agent_sessions,
    list_session_messages,
    prompt_session,
    retry_agent_session,
)
from hiraku.studio.schemas import (
    ElicitationDecision,
    PermissionDecision,
    SessionCreate,
    SessionPrompt,
    StudioSettings,
)
from hiraku.studio.server import create_app


def _app(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite'}")
    app = create_app(engine=engine, settings=StudioSettings())
    project_id, session_id = "contract-project", "contract-session"
    with app.state.sessions() as db:
        db.add(ProjectRow(id=project_id, name="Contract", root_path=str(tmp_path)))
        db.add(
            AgentSession(
                id=session_id,
                project_id=project_id,
                agent="opencode",
                title="Contract session",
                status="active",
            )
        )
        db.commit()
    return app, project_id, session_id


def test_openapi_has_ag_ui_streams_and_no_legacy_stream_routes(tmp_path) -> None:
    app, _, _ = _app(tmp_path)
    paths = app.openapi()["paths"]
    assert "/api/v1/projects/{project_id}/chats" not in paths
    assert "/api/v1/projects/{project_id}/sessions" in paths
    assert "/api/v1/projects/{project_id}/sessions/{session_id}/messages" in paths
    assert "/api/v1/projects/{project_id}/events/agui" in paths
    assert "/api/v1/projects/{project_id}/sessions/{session_id}/agui" in paths
    assert "/api/v1/projects/{project_id}/sessions/{session_id}/agui/thread" in paths
    assert "/api/v1/projects/{project_id}/sessions/{session_id}/agui/stream" in paths
    for path in (
        "/api/v1/projects/{project_id}/events/agui",
        "/api/v1/projects/{project_id}/sessions/{session_id}/agui",
    ):
        assert "text/event-stream" in paths[path]["post"]["responses"]["200"]["content"]
    assert (
        "text/event-stream"
        in paths["/api/v1/projects/{project_id}/sessions/{session_id}/agui/stream"][
            "get"
        ]["responses"]["200"]["content"]
    )
    assert "/api/v1/projects/{project_id}/events/stream" not in paths
    assert (
        "/api/v1/projects/{project_id}/sessions/{session_id}/events/stream" not in paths
    )


def test_api_rejects_nonlocal_hosts_and_cross_origin_mutations(tmp_path) -> None:
    app, _, _ = _app(tmp_path)
    client = TestClient(app)

    host_response = client.get("/api/v1/projects", headers={"host": "attacker.test"})
    origin_response = client.post(
        "/api/v1/projects",
        headers={"origin": "https://attacker.test"},
        json={"path": str(tmp_path)},
    )
    port_response = client.post(
        "/api/v1/projects",
        headers={"origin": "http://testserver:5173"},
        json={"path": str(tmp_path)},
    )

    assert host_response.status_code == 400
    assert origin_response.status_code == 403
    assert port_response.status_code == 403


def test_empty_sessions_are_the_persistent_resource(tmp_path, monkeypatch) -> None:
    app, project_id, _ = _app(tmp_path)
    submitted = []
    monkeypatch.setattr(
        "hiraku.agents.registry.AgentRegistry.resolve",
        lambda _registry, _agent: object(),
    )
    monkeypatch.setattr(
        "hiraku.agents.registry.AgentRegistry.enabled_by_default",
        lambda _registry, _agent: True,
    )
    monkeypatch.setattr(
        app.state.agent_manager,
        "submit",
        lambda session_id: submitted.append(session_id),
    )
    request = SimpleNamespace(app=app)
    with app.state.sessions() as db:
        created = create_agent_session(
            project_id,
            SessionCreate(agent="opencode", title="Empty study"),
            request,
            db,
        )
    assert created["id"] in submitted
    with app.state.sessions() as db:
        listed = list_agent_sessions(project_id, db)
        session = get_agent_session(project_id, created["id"], db)
    assert created["id"] in {row["id"] for row in listed}
    assert session["title"] == "Empty study"
    assert session["objective"] == ""


def test_fresh_sqlite_app_starts_and_retries_with_history(
    tmp_path, monkeypatch
) -> None:
    app, project_id, session_id = _app(tmp_path)
    # Startup recovery should not depend on an ACP harness installed locally.
    monkeypatch.setattr(
        "hiraku.agents.registry.AgentRegistry.resolve",
        lambda _registry, _agent: None,
    )
    submitted = []
    monkeypatch.setattr(
        app.state.agent_manager,
        "submit",
        lambda retry_id: submitted.append(retry_id),
    )
    with app.state.sessions() as db:
        session = db.get(AgentSession, session_id)
        session.status = "interrupted"
        session.native_session_id = "native-previous"
        session.worktree_path = str(tmp_path / "previous-worktree")
        db.add(
            Message(
                id="a-user",
                session_id=session_id,
                role="user",
                content="Continue the study",
                delivery_id="prompt-1",
            )
        )
        db.add(
            Message(
                id="b-assistant",
                session_id=session_id,
                role="assistant",
                content="I found an initial result.",
            )
        )
        db.add(
            SessionEvent(
                session_id=session_id,
                source="user",
                kind="prompt",
                delivery_id="prompt-1",
                payload={"text": "Continue the study", "message_id": "a-user"},
            )
        )
        db.commit()

    async def start_and_stop() -> None:
        async with app.router.lifespan_context(app):
            assert app.state.engine is not None

    import asyncio

    asyncio.run(start_and_stop())
    request = SimpleNamespace(app=app)
    with app.state.sessions() as db:
        result = retry_agent_session(project_id, session_id, request, db)
    retry_id = result["id"]
    assert retry_id in submitted
    with app.state.sessions() as db:
        retried = db.get(AgentSession, retry_id)
        history = list(
            db.scalars(
                select(Message)
                .where(Message.session_id == retry_id)
                .order_by(Message.created_at, Message.id)
            )
        )
    assert retried.native_session_id is None
    assert retried.worktree_path is None
    assert [(message.role, message.content) for message in history] == [
        ("user", "Continue the study"),
        ("assistant", "I found an initial result."),
    ]


def test_jobs_have_no_agent_session_dependency(tmp_path) -> None:
    app, project_id, session_id = _app(tmp_path)
    with app.state.sessions() as db:
        db.add(
            JobRow(
                id="independent-job",
                project_id=project_id,
                session_id=None,
                state="QUEUED",
                executor="local-detached",
                payload={"command": ["python", "train.py"]},
            )
        )
        session = db.get(AgentSession, session_id)
        session.status = "cancelled"
        db.commit()
    with app.state.sessions() as db:
        job = db.get(JobRow, "independent-job")
    assert job is not None and job.session_id is None and job.state == "QUEUED"


def test_deleting_active_chat_stops_and_removes_its_session_tree(tmp_path) -> None:
    app, project_id, session_id = _app(tmp_path)
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    marker = worktree / "result.txt"
    marker.write_text("preserve worktree files")
    with app.state.sessions() as db:
        root = db.get(AgentSession, session_id)
        root.worktree_path = str(worktree)
        child = AgentSession(
            id="delegated-session",
            project_id=project_id,
            parent_session_id=session_id,
            agent="opencode",
            status="active",
        )
        db.add(child)
        db.add_all(
            [
                Message(
                    id="root-message",
                    session_id=session_id,
                    role="user",
                    content="Research this",
                ),
                Message(
                    id="child-message",
                    session_id=child.id,
                    role="assistant",
                    content="Delegated result",
                ),
                SessionEvent(
                    session_id=session_id,
                    source="agent",
                    kind="completed",
                    payload={},
                ),
                JobRow(
                    id="attached-job",
                    project_id=project_id,
                    session_id=session_id,
                    state="COMPLETED",
                    executor="local-detached",
                    payload={"command": ["python", "train.py"]},
                ),
            ]
        )
        db.commit()

    with app.state.sessions() as db:
        response = delete_agent_session(project_id, session_id, db)
        assert response.status_code == 202
        assert db.get(AgentSession, session_id).status == "cancel_requested"
        assert db.get(AgentSession, "delegated-session").status == "cancel_requested"
        response = delete_agent_session(project_id, session_id, db)
        assert response.status_code == 202
        assert (
            db.scalar(
                select(func.count())
                .select_from(SessionEvent)
                .where(SessionEvent.kind == "cancel")
            )
            == 2
        )

    with app.state.sessions() as db:
        db.get(AgentSession, session_id).status = "cancelled"
        db.get(AgentSession, "delegated-session").status = "cancelled"
        db.commit()
    with app.state.sessions() as db:
        response = delete_agent_session(project_id, session_id, db)
        assert response.status_code == 204

    with app.state.sessions() as db:
        assert db.get(AgentSession, session_id) is None
        assert db.get(AgentSession, "delegated-session") is None
        assert db.get(JobRow, "attached-job").session_id is None
        assert (
            db.scalar(
                select(func.count())
                .select_from(Message)
                .where(Message.session_id.in_([session_id, "delegated-session"]))
            )
            == 0
        )
    assert marker.read_text() == "preserve worktree files"


def test_prompt_delivery_is_idempotent_and_persisted(tmp_path) -> None:
    app, project_id, session_id = _app(tmp_path)
    body = SessionPrompt(text="Check the analysis", client_id="retry-1")
    ids = []
    for _ in range(2):
        with app.state.sessions() as db:
            result = prompt_session(project_id, session_id, body, None, db)
            ids.append(result["id"])
    assert ids[0] == ids[1]
    with app.state.sessions() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(SessionEvent)
                .where(
                    SessionEvent.session_id == session_id,
                    SessionEvent.kind == "prompt",
                    SessionEvent.delivery_id == body.client_id,
                )
            )
            == 1
        )
        assert get_agent_session(project_id, session_id, db)["is_generating"] is True
        assert list_agent_sessions(project_id, db)[0]["is_generating"] is True
        command = db.scalar(
            select(SessionCommand).where(
                SessionCommand.session_id == session_id,
                SessionCommand.delivery_id == body.client_id,
            )
        )
        command.status = "completed"
        db.commit()
    with app.state.sessions() as db:
        assert get_agent_session(project_id, session_id, db)["is_generating"] is False
        assert list_agent_sessions(project_id, db)[0]["is_generating"] is False
        db.add(
            Message(
                id="assistant-retry-1",
                session_id=session_id,
                role="assistant",
                content="Done",
                delivery_id="assistant:retry-1",
            )
        )
        db.commit()
        messages = list_session_messages(project_id, session_id, db)
        assert any(
            message["role"] == "assistant" and message["client_id"] == "retry-1"
            for message in messages
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(Message)
                .where(
                    Message.session_id == session_id,
                    Message.delivery_id == body.client_id,
                )
            )
            == 1
        )


def test_permission_and_elicitation_payloads_are_validated(tmp_path) -> None:
    app, project_id, session_id = _app(tmp_path)
    options = [
        {"optionId": "allow", "name": "Allow once", "kind": "allow_once"},
        {"optionId": "deny", "name": "Reject", "kind": "reject_once"},
    ]
    with app.state.sessions() as db:
        db.add_all(
            [
                SessionEvent(
                    session_id=session_id,
                    source="agent",
                    kind="permission_request",
                    payload={"permission_id": "permission-1", "options": options},
                ),
                SessionEvent(
                    session_id=session_id,
                    source="agent",
                    kind="elicitation_request",
                    payload={
                        "elicitation_id": "elicitation-1",
                        "request_id": "native-request-1",
                    },
                ),
            ]
        )
        db.commit()

    with app.state.sessions() as db:
        try:
            decide_permission(
                project_id,
                session_id,
                "permission-1",
                PermissionDecision(option_id="not-offered"),
                db,
            )
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 422
        else:
            raise AssertionError("Unoffered ACP permission option was accepted")
    with app.state.sessions() as db:
        decide_permission(
            project_id,
            session_id,
            "permission-1",
            PermissionDecision(option_id="allow"),
            db,
        )
        answer_elicitation(
            project_id,
            session_id,
            "elicitation-1",
            ElicitationDecision(request_id="native-request-1", action="cancel"),
            db,
        )
    with app.state.sessions() as db:
        permission = db.scalar(
            select(SessionEvent).where(SessionEvent.kind == "permission_response")
        )
        answer = db.scalar(
            select(SessionEvent).where(SessionEvent.kind == "elicitation_response")
        )
        assert permission.payload["option_id"] == "allow"
        assert answer.payload["action"] == "cancel"
