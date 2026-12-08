from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from hiraku.studio.api import StudioSettings, create_app


def test_email_password_registration_login_and_logout() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    app = create_app(
        settings=StudioSettings(session_secret="test-secret", cookie_secure=False),
        engine=engine,
        create_schema=True,
    )
    with TestClient(app) as client:
        body = {"email": "Researcher@Example.org", "password": "long test password"}
        registered = client.post("/api/v1/auth/register", json=body)
        assert registered.status_code == 201
        assert registered.json()["email"] == "researcher@example.org"
        assert client.get("/api/v1/me").status_code == 200
        project = client.post("/api/v1/projects", json={"name": "Test project"})
        assert project.status_code == 201
        project_id = project.json()["id"]
        assert client.get("/api/v1/projects").json()[0]["id"] == project_id
        runner = client.post(
            f"/api/v1/projects/{project_id}/runners",
            json={"name": "local", "capabilities": ["local-detached"]},
        )
        assert runner.status_code == 201
        job = client.post(
            f"/api/v1/projects/{project_id}/jobs",
            json={
                "runner_id": runner.json()["id"],
                "executor": "local-detached",
                "command": ["python", "train.py"],
            },
        )
        assert job.status_code == 202
        assert client.post("/api/v1/auth/logout").status_code == 204
        assert client.get("/api/v1/me").status_code == 401
        assert (
            client.post(
                "/api/v1/auth/login", json={**body, "email": "researcher@example.org"}
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "researcher@example.org", "password": "wrong password"},
            ).status_code
            == 401
        )
        assert client.post("/api/v1/auth/register", json=body).status_code == 409


def test_session_protocol_cancellation_permissions_and_state_transitions() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    app = create_app(
        settings=StudioSettings(session_secret="test-secret", cookie_secure=False),
        engine=engine,
        create_schema=True,
    )
    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/register",
            json={"email": "researcher@example.org", "password": "long test password"},
        )
        project_id = client.post(
            "/api/v1/projects", json={"name": "Protocol test"}
        ).json()["id"]
        runner = client.post(
            f"/api/v1/projects/{project_id}/runners",
            json={"name": "local", "capabilities": ["acp:codex"]},
        ).json()
        runner_headers = {"Authorization": f"Bearer {runner['token']}"}

        queued = client.post(
            f"/api/v1/projects/{project_id}/sessions",
            json={"runner_id": runner["id"], "agent": "codex"},
        ).json()
        assert (
            client.post(
                f"/api/v1/projects/{project_id}/sessions/{queued['id']}/cancel"
            ).json()["status"]
            == "cancelled"
        )
        assert (
            client.post("/api/v1/runner/tasks/claim", headers=runner_headers).json()
            is None
        )

        created = client.post(
            f"/api/v1/projects/{project_id}/sessions",
            json={"runner_id": runner["id"], "agent": "codex"},
        ).json()
        claimed = client.post("/api/v1/runner/tasks/claim", headers=runner_headers)
        assert claimed.json()["id"] == created["id"]
        base = f"/api/v1/projects/{project_id}/sessions/{created['id']}"
        assert client.post(f"{base}/prompt", json={"text": "queued"}).status_code == 202
        inbox = client.get(
            f"/api/v1/runner/sessions/{created['id']}/inbox",
            headers=runner_headers,
        ).json()
        assert inbox[0]["payload"]["text"] == "queued"

        report = f"/api/v1/runner/sessions/{created['id']}/result"
        assert (
            client.post(
                report, headers=runner_headers, json={"status": "active"}
            ).status_code
            == 200
        )
        assert (
            client.post(
                report, headers=runner_headers, json={"status": "queued"}
            ).status_code
            == 422
        )
        event_url = f"/api/v1/runner/sessions/{created['id']}/events"
        assert (
            client.post(
                event_url,
                headers=runner_headers,
                json={
                    "kind": "permission_request",
                    "payload": {"permission_id": "perm-1"},
                },
            ).status_code
            == 201
        )
        browser_events = client.get(f"{base}/events").json()
        assert any(event["kind"] == "permission_request" for event in browser_events)
        permission_url = f"{base}/permissions/perm-1"
        assert (
            client.post(
                f"{base}/permissions/unknown", json={"decision": "allow"}
            ).status_code
            == 404
        )
        assert (
            client.post(permission_url, json={"decision": "allow"}).status_code == 202
        )
        inbox = client.get(
            f"/api/v1/runner/sessions/{created['id']}/inbox?after={inbox[-1]['id']}",
            headers=runner_headers,
        ).json()
        assert inbox[-1]["payload"] == {
            "permission_id": "perm-1",
            "decision": "allow",
        }
        assert client.post(permission_url, json={"decision": "deny"}).status_code == 409
        assert (
            client.post(
                report, headers=runner_headers, json={"status": "completed"}
            ).status_code
            == 200
        )
        assert (
            client.post(
                report, headers=runner_headers, json={"status": "active"}
            ).status_code
            == 409
        )


def test_runner_delete_revokes_token_and_preserves_job_history() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    app = create_app(
        settings=StudioSettings(session_secret="test-secret", cookie_secure=False),
        engine=engine,
        create_schema=True,
    )
    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/register",
            json={"email": "researcher@example.org", "password": "long test password"},
        )
        project_id = client.post(
            "/api/v1/projects", json={"name": "Runner removal"}
        ).json()["id"]
        runner = client.post(
            f"/api/v1/projects/{project_id}/runners",
            json={"name": "lab-gpu", "capabilities": ["local-detached"]},
        ).json()
        runner_headers = {"Authorization": f"Bearer {runner['token']}"}
        job = client.post(
            f"/api/v1/projects/{project_id}/jobs",
            json={
                "runner_id": runner["id"],
                "executor": "local-detached",
                "command": ["python", "train.py"],
            },
        ).json()

        removed = client.delete(f"/api/v1/projects/{project_id}/runners/{runner['id']}")

        assert removed.status_code == 204
        assert client.get(f"/api/v1/projects/{project_id}/runners").json() == []
        assert (
            client.get(f"/api/v1/projects/{project_id}/jobs").json()[0]["id"]
            == job["id"]
        )
        assert (
            client.post(
                "/api/v1/runner/tasks/claim", headers=runner_headers
            ).status_code
            == 401
        )


def test_chat_messages_persist_independently_of_agent_session() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    app = create_app(
        settings=StudioSettings(session_secret="test-secret", cookie_secure=False),
        engine=engine,
        create_schema=True,
    )
    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/register",
            json={"email": "researcher@example.org", "password": "long test password"},
        )
        project_id = client.post("/api/v1/projects", json={"name": "Chat test"}).json()[
            "id"
        ]
        runner = client.post(
            f"/api/v1/projects/{project_id}/runners",
            json={"name": "local", "capabilities": ["acp:codex"]},
        ).json()
        headers = {"Authorization": f"Bearer {runner['token']}"}
        created = client.post(
            f"/api/v1/projects/{project_id}/chats",
            json={
                "title": "Model generalization",
                "objective": "Compare regularization approaches.",
                "runner_id": runner["id"],
                "agent": "codex",
            },
        )
        assert created.status_code == 202
        chat = created.json()
        session_id = chat["primary_session_id"]
        prompt = client.post(
            f"/api/v1/projects/{project_id}/chats/{chat['id']}/messages",
            json={"text": "Also test data augmentation.", "client_id": "prompt-2"},
        )
        assert prompt.status_code == 202
        task = client.post("/api/v1/runner/tasks/claim", headers=headers).json()
        assert task["chat_id"] == chat["id"]
        client.post(
            f"/api/v1/runner/sessions/{session_id}/result",
            headers=headers,
            json={
                "status": "active",
                "native_session_id": "native-primary",
                "worktree_path": "/tmp/primary",
            },
        )
        child = client.post(
            f"/api/v1/runner/sessions/{session_id}/children",
            headers=headers,
            json={"agent": "codex", "task": "Compare data augmentation."},
        )
        assert child.status_code == 202
        child_task = client.post("/api/v1/runner/tasks/claim", headers=headers).json()
        assert child_task["id"] == child.json()["id"]
        assert child_task["parent_session_id"] == session_id
        assert child_task["task"] == "Compare data augmentation."
        client.post(
            f"/api/v1/projects/{project_id}/chats/{chat['id']}/messages",
            json={
                "text": "Try random rotations.",
                "client_id": "child-steering",
                "session_id": child.json()["id"],
            },
        )
        child_inbox = client.get(
            f"/api/v1/runner/sessions/{child.json()['id']}/inbox",
            headers=headers,
        ).json()
        assert child_inbox[-1]["payload"]["text"] == "Try random rotations."
        assert (
            client.delete(
                f"/api/v1/projects/{project_id}/chats/{chat['id']}"
            ).status_code
            == 409
        )
        client.post(
            f"/api/v1/runner/sessions/{session_id}/chat-message",
            headers=headers,
            json={"content": "I will compare weight decay and dropout."},
        )
        messages = client.get(
            f"/api/v1/projects/{project_id}/chats/{chat['id']}/messages"
        )
        assert [message["content"] for message in messages.json()] == [
            "Compare regularization approaches.",
            "Also test data augmentation.",
            "Try random rotations.",
            "I will compare weight decay and dropout.",
        ]
        client.post(
            f"/api/v1/runner/sessions/{session_id}/result",
            headers=headers,
            json={"status": "failed"},
        )
        assert (
            client.get(
                f"/api/v1/projects/{project_id}/chats/{chat['id']}/messages"
            ).status_code
            == 200
        )
        client.post(
            f"/api/v1/runner/sessions/{child.json()['id']}/result",
            headers=headers,
            json={"status": "failed"},
        )
        assert (
            client.delete(
                f"/api/v1/projects/{project_id}/chats/{chat['id']}"
            ).status_code
            == 204
        )
        assert client.get(f"/api/v1/projects/{project_id}/chats").json() == []
        client.post("/api/v1/auth/logout")
        client.post(
            "/api/v1/auth/register",
            json={"email": "other@example.org", "password": "another test password"},
        )
        assert (
            client.get(
                f"/api/v1/projects/{project_id}/chats/{chat['id']}/messages"
            ).status_code
            == 404
        )
