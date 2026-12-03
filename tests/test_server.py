from __future__ import annotations

import time

import pytest
from starlette.testclient import TestClient

from hiraku.project import Project
from hiraku.server import EventTail, create_app
from hiraku.workflows import sessions
from hiraku.workflows.langgraph import start_workflow, workflow_status

TOKEN = "test-token"


@pytest.fixture
def client(workflow_project: Project) -> TestClient:
    return TestClient(
        create_app(workflow_project, token=TOKEN), base_url="http://localhost"
    )


def _post(client: TestClient, path: str, body: dict, token: str = TOKEN):
    return client.post(path, json=body, headers={"X-Hiraku-Token": token})


def test_the_page_carries_the_token(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert f'content="{TOKEN}"' in page.text


def test_only_loopback_hosts_are_served(workflow_project: Project) -> None:
    other = TestClient(create_app(workflow_project), base_url="http://example.org")
    assert other.get("/api/sessions").status_code == 403


def test_sessions_pending_and_an_answer(
    client: TestClient, workflow_project: Project
) -> None:
    started = start_workflow("count-steps", {"count": 2}, project=workflow_project)
    session_id = started["workflow_session_id"]

    listed = client.get("/api/sessions").json()
    assert [entry["workflow_session_id"] for entry in listed] == [session_id]
    assert "arguments" not in listed[0]
    [item] = client.get("/api/pending").json()
    assert item["workflow_session_id"] == session_id
    assert item["checkpoint_id"] == started["checkpoint_id"]
    assert "response_schema" in item["value"]
    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["arguments"] == {"count": 2}
    assert detail["events"][0]["type"] == "session.created"

    answer = {
        "checkpoint_id": item["checkpoint_id"],
        "response": {"token": item["value"]["data"]["token"], "decision": "finish"},
    }
    path = f"/api/sessions/{session_id}/resume"
    assert _post(client, path, answer, token="wrong").status_code == 403
    assert client.post(path, json=answer).status_code == 403
    resumed = _post(client, path, answer)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "running"
    deadline = time.monotonic() + 60
    while workflow_status(session_id, project=workflow_project)["status"] != (
        "completed"
    ):
        assert time.monotonic() < deadline
        time.sleep(0.2)
    assert client.get("/api/pending").json() == []
    stale = _post(client, path, answer)
    assert stale.status_code == 400
    assert "not waiting" in stale.json()["error"]


def test_run_and_stop_check_the_session_state(
    client: TestClient, workflow_project: Project
) -> None:
    started = start_workflow("count-steps", project=workflow_project)
    session_id = started["workflow_session_id"]
    again = _post(client, f"/api/sessions/{session_id}/run", {})
    assert again.status_code == 400
    assert "only a failed or queued" in again.json()["error"]
    stop = _post(client, f"/api/sessions/{session_id}/stop", {})
    assert stop.status_code == 400


def test_start_runs_a_detached_session(
    client: TestClient, workflow_project: Project
) -> None:
    started = _post(
        client, "/api/workflows/count-steps/sessions", {"arguments": {"count": 1}}
    )
    assert started.status_code == 200, started.text
    session_id = started.json()["workflow_session_id"]
    deadline = time.monotonic() + 60
    while workflow_status(session_id, project=workflow_project)["status"] != (
        "waiting"
    ):
        assert time.monotonic() < deadline
        time.sleep(0.2)
    assert "count-steps" in [item["id"] for item in client.get("/api/workflows").json()]


def test_the_event_tail_returns_only_new_complete_lines(
    workflow_project: Project,
) -> None:
    sessions.append_event(workflow_project, "count-steps:" + "a" * 32, "old")
    tail = EventTail(workflow_project)
    assert tail.read() == []
    sessions.append_event(workflow_project, "count-steps:" + "a" * 32, "new")
    sessions.append_event(workflow_project, "count-steps:" + "b" * 32, "other")
    path = next((workflow_project.root / ".hiraku" / "events").glob("*a*.jsonl"))
    with path.open("a") as stream:
        stream.write('{"type": "half')
    assert [event["type"] for event in tail.read()] == ["new", "other"]
    with path.open("a") as stream:
        stream.write('"}\n')
    assert [event["type"] for event in tail.read()] == ["half"]
