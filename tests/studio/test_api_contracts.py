from types import SimpleNamespace

from sqlalchemy import create_engine, func, select

from hiraku.studio.api import StudioSettings, create_app
from hiraku.studio.api_schemas import (
    ElicitationDecision,
    PermissionDecision,
    SessionCreate,
    SessionPrompt,
)
from hiraku.studio.database import (
    AgentSession,
    JobRow,
    Message,
    ProjectRow,
    SessionEvent,
)
from hiraku.studio.routes.sessions import (
    answer_elicitation,
    create_agent_session,
    decide_permission,
    get_agent_session,
    list_agent_sessions,
    prompt_session,
    retry_agent_session,
)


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


def test_openapi_has_unified_sessions_and_sse(tmp_path) -> None:
    app, _, _ = _app(tmp_path)
    paths = app.openapi()["paths"]
    assert "/api/v1/projects/{project_id}/chats" not in paths
    assert "/api/v1/projects/{project_id}/sessions" in paths
    assert "/api/v1/projects/{project_id}/sessions/{session_id}/messages" in paths
    for path in (
        "/api/v1/projects/{project_id}/events/stream",
        "/api/v1/projects/{project_id}/sessions/{session_id}/events/stream",
    ):
        assert "text/event-stream" in paths[path]["get"]["responses"]["200"]["content"]


def test_empty_sessions_are_the_persistent_resource(tmp_path, monkeypatch) -> None:
    app, project_id, _ = _app(tmp_path)
    submitted = []
    monkeypatch.setattr(
        "hiraku.studio.agents.registry.AgentRegistry.resolve",
        lambda _registry, _agent: object(),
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
    assert result.id in submitted
    with app.state.sessions() as db:
        retried = db.get(AgentSession, result.id)
        history = list(
            db.scalars(
                select(Message)
                .where(Message.session_id == result.id)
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
