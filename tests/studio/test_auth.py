import hashlib
import json
import subprocess
from threading import Event

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from hiraku.project import Project
from hiraku.studio.api import StudioSettings, create_app
from hiraku.studio.database import AgentSession, Runner, SessionEvent


def test_local_projects_and_filesystem_records(tmp_path) -> None:
    project = Project.create(tmp_path, install_skill=False, install_mcp=False)
    project.vault.create(
        "methods/baseline",
        type="method",
        title="Baseline",
        markdown="# Local record",
    )
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    settings = StudioSettings(start_runner=False)
    with TestClient(create_app(engine=engine, settings=settings)) as client:
        opened = client.post(
            "/api/v1/projects",
            json={"name": "Digits research", "path": str(tmp_path)},
        )
        assert opened.status_code == 201
        project_id = opened.json()["id"]
        invalid_cursor = client.get(
            f"/api/v1/projects/{project_id}/events/stream",
            headers={"Last-Event-ID": "not-a-number"},
        )
        assert invalid_cursor.status_code == 400
        assert (
            client.get(
                f"/api/v1/projects/{project_id}/events/stream",
                headers={"Last-Event-ID": "-1"},
            ).status_code
            == 400
        )
        assert opened.json()["name"] == "Digits research"
        assert opened.json()["path"] == str(tmp_path.resolve())
        assert client.get("/api/v1/projects").json()[0]["id"] == project_id

        records = client.get(f"/api/v1/projects/{project_id}/records").json()
        assert records[0]["id"] == "methods/baseline"
        assert records[0]["markdown"] == "# Local record"
        assert (
            client.get(
                f"/api/v1/projects/{project_id}/records/methods/baseline"
            ).json()["title"]
            == "Baseline"
        )

        record_url = f"/api/v1/projects/{project_id}/records/methods/baseline"
        current = client.get(record_url)
        update = client.put(
            record_url,
            headers={"If-Match": current.headers["etag"]},
            json={"type": "method", "title": "Updated", "markdown": "# Edited"},
        )
        assert update.status_code == 200
        assert project.vault.load("methods/baseline").title == "Updated"
        stale = client.put(
            record_url,
            headers={"If-Match": current.headers["etag"]},
            json={"type": "method", "title": "Stale", "markdown": "stale"},
        )
        assert stale.status_code == 412

        invalid = client.post(
            "/api/v1/projects",
            json={
                "path": str(tmp_path / "not-a-project"),
                "initialize": False,
            },
        )
        assert invalid.status_code == 422
        assert client.post("/api/v1/auth/login", json={}).status_code == 404


def test_project_creation_resolves_relative_location(tmp_path, monkeypatch) -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    monkeypatch.chdir(tmp_path)
    location = tmp_path / "relative-project"
    with TestClient(
        create_app(engine=engine, settings=StudioSettings(start_runner=False))
    ) as client:
        created = client.post(
            "/api/v1/projects",
            json={"name": "Relative project", "path": "./relative-project"},
        )

    assert created.status_code == 201
    assert created.json()["name"] == "Relative project"
    assert created.json()["path"] == str(location.resolve())
    assert (location / "hiraku.yml").is_file()


def test_api_opens_project_from_serve_directory(tmp_path) -> None:
    Project.create(tmp_path, install_skill=False, install_mcp=False)
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    settings = StudioSettings(project_path=str(tmp_path), start_runner=False)
    with TestClient(create_app(engine=engine, settings=settings)) as client:
        projects = client.get("/api/v1/projects").json()
        assert len(projects) == 1
        assert projects[0]["path"] == str(tmp_path.resolve())


def test_session_artifacts_stay_inside_the_owned_worktree(tmp_path) -> None:
    Project.create(tmp_path, install_skill=False, install_mcp=False)
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "test@example.org"],
        check=True,
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-m", "baseline"],
        check=True,
        capture_output=True,
    )
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with TestClient(
        create_app(engine=engine, settings=StudioSettings(start_runner=False))
    ) as client:
        project_id = client.post(
            "/api/v1/projects", json={"path": str(tmp_path)}
        ).json()["id"]
        with client.app.state.sessions() as db:
            runner = db.scalar(select(Runner).where(Runner.project_id == project_id))
            worktree = tmp_path / ".hiraku" / "studio" / "worktrees" / "test-session"
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(tmp_path),
                    "worktree",
                    "add",
                    "--detach",
                    str(worktree),
                    "HEAD",
                ],
                check=True,
                capture_output=True,
            )
            (worktree / "results").mkdir(parents=True)
            (worktree / "train.py").write_text("print('hello')\n", encoding="utf-8")
            (worktree / "results" / "scores.csv").write_text(
                'name,score\n"model, v2",0.9\n', encoding="utf-8"
            )
            (worktree / ".private.csv").write_text("secret", encoding="utf-8")
            (worktree / "hiraku" / "records").mkdir(parents=True)
            (worktree / "hiraku" / "records" / "new-record.md").write_text(
                "# Not a run artifact\n", encoding="utf-8"
            )
            db.add(
                AgentSession(
                    id="test-session",
                    project_id=project_id,
                    runner_id=runner.id,
                    owner_id="local-user",
                    agent="codex",
                    status="completed",
                    worktree_path=str(worktree),
                )
            )
            db.commit()

        base = f"/api/v1/projects/{project_id}/sessions/test-session"
        tree = client.get(f"{base}/tree")
        assert {entry["path"] for entry in tree.json()} == {
            "hiraku",
            "hiraku.yml",
            "results",
            "train.py",
        }
        source = client.get(f"{base}/file", params={"path": "train.py"})
        assert source.text == "print('hello')\n"
        assert (
            client.get(f"{base}/file", params={"path": ".private.csv"}).status_code
            == 404
        )
        listed = client.get(f"{base}/artifacts")
        assert listed.status_code == 200
        assert [item["path"] for item in listed.json()] == ["results/scores.csv"]
        assert (
            client.get(
                f"{base}/artifact", params={"path": "hiraku/records/new-record.md"}
            ).status_code
            == 404
        )
        table = client.get(f"{base}/artifact", params={"path": "results/scores.csv"})
        assert table.json() == {
            "rows": [["name", "score"], ["model, v2", "0.9"]],
            "truncated": False,
        }
        downloaded = client.get(
            f"{base}/artifact",
            params={"path": "results/scores.csv", "download": "true"},
        )
        assert downloaded.text == 'name,score\n"model, v2",0.9\n'
        assert (
            client.get(
                f"{base}/artifact", params={"path": "../../secrets.csv"}
            ).status_code
            == 404
        )


def test_studio_manages_local_runner_for_agent_sessions(tmp_path, monkeypatch) -> None:
    Project.create(tmp_path, install_skill=False, install_mcp=False)
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    from hiraku.studio import runner

    monkeypatch.setattr(
        runner, "_capabilities", lambda: ["local-detached", "acp:codex"]
    )
    launches = []
    launched = Event()

    def start(client, root, interval=3):
        launches.append((client.url, root, bool(client.token)))
        launched.set()

    monkeypatch.setattr(runner, "run_runner", start)
    app = create_app(
        engine=engine,
        settings=StudioSettings(start_runner=True, api_url="http://127.0.0.1:8000"),
    )
    with TestClient(app) as client:
        project_id = client.post(
            "/api/v1/projects", json={"path": str(tmp_path)}
        ).json()["id"]
        local_runner = client.get(f"/api/v1/projects/{project_id}/runners").json()[0]
        assert (
            client.put(
                f"/api/v1/projects/{project_id}/runners/{local_runner['id']}/agents",
                json={"agents": {"codex": True}},
            ).status_code
            == 200
        )
        chat = client.post(
            f"/api/v1/projects/{project_id}/chats",
            json={
                "title": "Local agent",
                "objective": "Inspect the project",
                "runner_id": local_runner["id"],
                "agent": "codex",
            },
        )
        assert chat.status_code == 202
        assert chat.json()["sessions"][0]["status"] == "queued"

    assert launched.wait(1)
    assert launches == [("http://127.0.0.1:8000", tmp_path.resolve(), True)]


def test_local_agent_queue_cancellation_permissions_and_chat_history(tmp_path) -> None:
    Project.create(tmp_path, install_skill=False, install_mcp=False)
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    settings = StudioSettings(start_runner=False)
    with TestClient(create_app(engine=engine, settings=settings)) as client:
        project_id = client.post(
            "/api/v1/projects", json={"path": str(tmp_path)}
        ).json()["id"]
        token = "local-test-token"
        runner = Runner(
            id="test-runner",
            project_id=project_id,
            owner_id="local-user",
            name="Test local process",
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            capabilities_json=json.dumps(["acp:codex"]),
        )
        with client.app.state.sessions() as db:
            db.add(runner)
            db.commit()
        headers = {"Authorization": f"Bearer {token}"}
        base = f"/api/v1/projects/{project_id}"
        disabled = client.post(
            f"{base}/chats/draft",
            json={"runner_id": runner.id, "agent": "codex"},
        )
        assert disabled.status_code == 409
        assert (
            client.post(
                f"{base}/sessions", json={"runner_id": runner.id, "agent": "codex"}
            ).status_code
            == 409
        )
        configured = client.put(
            f"{base}/runners/{runner.id}/agents", json={"agents": {"codex": True}}
        )
        assert configured.status_code == 200
        runner_info = next(
            item
            for item in client.get(f"{base}/runners").json()
            if item["id"] == runner.id
        )
        assert runner_info["enabled_agents"] == {
            "opencode": True,
            "codex": True,
        }

        cancelled = client.post(
            f"{base}/sessions", json={"runner_id": runner.id, "agent": "codex"}
        ).json()
        assert client.post(f"{base}/sessions/{cancelled['id']}/cancel").json() == {
            "status": "cancelled"
        }
        assert client.post("/api/v1/runner/tasks/claim", headers=headers).json() is None

        chat = client.post(
            f"{base}/chats",
            json={
                "title": "Local study",
                "objective": "Inspect the project",
                "runner_id": runner.id,
                "agent": "codex",
            },
        ).json()
        session_id = chat["primary_session_id"]
        claimed = client.post("/api/v1/runner/tasks/claim", headers=headers).json()
        assert claimed["id"] == session_id
        session_url = f"{base}/sessions/{session_id}"
        first_prompt = client.post(
            f"{base}/chats/{chat['id']}/messages",
            json={
                "text": "Check the records",
                "session_id": session_id,
                "client_id": "prompt-2",
            },
        )
        assert first_prompt.status_code == 202
        repeated_prompt = client.post(
            f"{base}/chats/{chat['id']}/messages",
            json={
                "text": "Check the records",
                "session_id": session_id,
                "client_id": "prompt-2",
            },
        )
        assert repeated_prompt.json()["id"] == first_prompt.json()["id"]
        assert (
            client.post(
                f"{base}/chats/{chat['id']}/messages",
                json={
                    "text": "Different request",
                    "session_id": session_id,
                    "client_id": "prompt-2",
                },
            ).status_code
            == 409
        )
        inbox = client.get(
            f"/api/v1/runner/sessions/{session_id}/inbox", headers=headers
        ).json()
        assert [event["payload"]["text"] for event in inbox] == [
            "Inspect the project",
            "Check the records",
        ]
        assert client.post(
            f"{session_url}/prompt/cancel", json={"client_id": "prompt-2"}
        ).json() == {"status": "cancel_requested"}
        assert (
            client.post(
                f"/api/v1/runner/sessions/{session_id}/result",
                headers=headers,
                json={"status": "active", "native_session_id": "native"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/runner/sessions/{session_id}/events",
                headers=headers,
                json={
                    "kind": "permission_request",
                    "payload": {"permission_id": "permission-1"},
                },
            ).status_code
            == 201
        )
        renamed = client.patch(
            f"{base}/chats/{chat['id']}", json={"title": "  New session name  "}
        )
        assert renamed.status_code == 200
        assert renamed.json() == {"title": "New session name"}
        assert (
            client.patch(f"{base}/chats/{chat['id']}", json={"title": "  "}).status_code
            == 422
        )
        assert (
            client.patch(
                f"{base}/chats/{chat['id']}", json={"title": "x" * 201}
            ).status_code
            == 422
        )
        listed_session = client.get(f"{base}/chats").json()[0]["sessions"][0]
        assert listed_session["waiting_for_input"] is True
        assert (
            client.post(
                f"{session_url}/permissions/permission-1",
                json={"decision": "allow"},
            ).status_code
            == 202
        )
        assert (
            client.post(
                f"/api/v1/runner/sessions/{session_id}/events",
                headers=headers,
                json={
                    "kind": "elicitation_request",
                    "payload": {
                        "elicitation_id": "elicitation-1",
                        "request_id": "agent-request-1",
                        "message": "Which dataset should I use?",
                        "mode": {
                            "requestedSchema": {
                                "properties": {"dataset": {"type": "string"}}
                            }
                        },
                    },
                },
            ).status_code
            == 201
        )
        waiting = client.get(f"{base}/chats").json()[0]["sessions"][0]
        assert waiting["waiting_for_input"] is True
        elicitation = client.post(
            f"{session_url}/elicitation/elicitation-1",
            json={
                "request_id": "agent-request-1",
                "action": "accept",
                "content": {"dataset": "alpine-2024"},
            },
        )
        assert elicitation.status_code == 202
        assert elicitation.json() == {"status": "submitted"}
        waiting = client.get(f"{base}/chats").json()[0]["sessions"][0]
        assert waiting["waiting_for_input"] is False
        assert (
            client.post(
                f"{session_url}/elicitation/elicitation-1",
                json={
                    "request_id": "agent-request-1",
                    "action": "accept",
                    "content": {},
                },
            ).status_code
            == 409
        )
        responses = client.get(
            f"/api/v1/runner/sessions/{session_id}/inbox", headers=headers
        ).json()
        assert responses[-1]["kind"] == "elicitation_response"
        assert responses[-1]["payload"]["content"] == {"dataset": "alpine-2024"}
        listed_session = client.get(f"{base}/chats").json()[0]["sessions"][0]
        assert listed_session["waiting_for_input"] is False
        messages = client.get(f"{base}/chats/{chat['id']}/messages").json()
        assert [message["content"] for message in messages] == [
            "Inspect the project",
            "Check the records",
        ]
        assistant_url = f"/api/v1/runner/sessions/{session_id}/chat-message"
        assistant = client.post(
            assistant_url,
            headers=headers,
            json={"content": "Result", "delivery_id": "assistant-1"},
        )
        assert assistant.status_code == 201
        assert (
            client.post(
                assistant_url,
                headers=headers,
                json={"content": "Result", "delivery_id": "assistant-1"},
            ).json()["id"]
            == assistant.json()["id"]
        )
        assert (
            client.post(
                assistant_url,
                headers=headers,
                json={"content": "Changed", "delivery_id": "assistant-1"},
            ).status_code
            == 409
        )
        assert (
            client.post(f"{session_url}/cancel").json()["status"] == "cancel_requested"
        )
        assert (
            client.post(
                f"/api/v1/runner/sessions/{session_id}/result",
                headers=headers,
                json={"status": "cancelled"},
            ).status_code
            == 200
        )


def test_chat_draft_model_selection_and_discard(tmp_path) -> None:
    Project.create(tmp_path, install_skill=False, install_mcp=False)
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    app = create_app(engine=engine, settings=StudioSettings(start_runner=False))
    with TestClient(app) as client:
        project_id = client.post(
            "/api/v1/projects", json={"path": str(tmp_path)}
        ).json()["id"]
        token = "draft-runner-token"
        runner = Runner(
            id="draft-runner",
            project_id=project_id,
            owner_id="local-user",
            name="Draft runner",
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            capabilities_json=json.dumps(["acp:opencode"]),
        )
        with client.app.state.sessions() as db:
            db.add(runner)
            db.commit()
        base = f"/api/v1/projects/{project_id}"
        headers = {"Authorization": f"Bearer {token}"}
        draft = client.post(
            f"{base}/chats/draft",
            json={"runner_id": runner.id, "agent": "opencode"},
        ).json()
        session_id = draft["primary_session_id"]
        assert client.get(f"{base}/chats").json() == []

        with client.app.state.sessions() as db:
            session = db.get(AgentSession, session_id)
            session.status = "active"
            db.add(
                SessionEvent(
                    session_id=session_id,
                    source="agent",
                    kind="session_config_options",
                    payload_json=json.dumps(
                        {
                            "options": [
                                {
                                    "id": "model",
                                    "options": [
                                        {"value": "provider/model-a", "name": "Model A"}
                                    ],
                                }
                            ]
                        }
                    ),
                )
            )
            db.commit()

        invalid = client.post(
            f"{base}/chats/{draft['id']}/start",
            json={
                "objective": "Compare results",
                "config_id": "model",
                "value": "wrong",
            },
        )
        assert invalid.status_code == 422
        started = client.post(
            f"{base}/chats/{draft['id']}/start",
            json={
                "objective": "Compare results",
                "config_id": "model",
                "value": "provider/model-a",
            },
        )
        assert started.status_code == 202
        assert started.json()["objective"] == "Compare results"
        inbox = client.get(
            f"/api/v1/runner/sessions/{session_id}/inbox", headers=headers
        ).json()
        assert [event["kind"] for event in inbox] == ["config_option", "prompt"]

        abandoned = client.post(
            f"{base}/chats/draft",
            json={"runner_id": runner.id, "agent": "opencode"},
        ).json()
        discarded = client.delete(f"{base}/chats/{abandoned['id']}/draft")
        assert discarded.status_code == 204
        with client.app.state.sessions() as db:
            assert db.get(AgentSession, abandoned["primary_session_id"]) is None

        created = client.post(
            f"{base}/chats",
            json={
                "runner_id": runner.id,
                "agent": "opencode",
                "title": "Compare models",
                "objective": "Compare the results",
            },
        )
        assert created.status_code == 202
        assert created.json()["sessions"][0]["status"] == "queued"
