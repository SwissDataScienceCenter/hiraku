from __future__ import annotations

import os
import shutil
import subprocess
import time

import pytest

from hiraku.errors import ValidationError
from hiraku.project import Project
from hiraku.workflows import sessions
from hiraku.workflows.langgraph import (
    checkpoint_database,
    resume_workflow,
    run_session,
    start_workflow,
    workflow_status,
)


def _answer(project: Project, result: dict, decision: str = "continue") -> dict:
    token = result["interrupts"][0]["value"]["data"]["token"]
    return {"token": token, "decision": decision}


def _until(predicate, timeout: float = 60.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    raise AssertionError("Timed out")


def test_each_session_has_its_own_checkpoints_index_and_events(
    workflow_project: Project,
) -> None:
    first = start_workflow("count-steps", {"count": 2}, project=workflow_project)
    second = start_workflow("count-steps", {"count": 2}, project=workflow_project)
    one, two = first["workflow_session_id"], second["workflow_session_id"]

    assert checkpoint_database(workflow_project, one).is_file()
    assert checkpoint_database(workflow_project, one) != checkpoint_database(
        workflow_project, two
    )
    entry = sessions.load(workflow_project, one)
    assert entry is not None
    assert entry["status"] == "waiting"
    assert entry["arguments"] == {"count": 2}
    assert entry["checkpoint_id"] == first["checkpoint_id"]
    types = [event["type"] for event in sessions.events(workflow_project, one)]
    assert types[:2] == ["session.created", "session.started"]
    assert "step.finished" in types
    assert types[-1] == "session.waiting"

    done = resume_workflow(
        one,
        _answer(workflow_project, first, "finish"),
        project=workflow_project,
        checkpoint_id=first["checkpoint_id"],
    )
    assert done["status"] == "completed"
    assert sessions.load(workflow_project, one)["status"] == "completed"
    assert sessions.load(workflow_project, two)["status"] == "waiting"
    later = sessions.events(workflow_project, one, since=len(types))
    assert [event["type"] for event in later][0] == "session.resumed"
    assert later[-1]["type"] == "session.completed"
    assert [event["seq"] for event in sessions.events(workflow_project, one)] == list(
        range(1, len(types) + len(later) + 1)
    )


def test_a_detached_runner_advances_the_session(workflow_project: Project) -> None:
    started = start_workflow(
        "count-steps", {"count": 2}, project=workflow_project, detach=True
    )
    session_id = started["workflow_session_id"]
    assert started["status"] == "running"
    waiting = _until(
        lambda: (
            status
            if (status := workflow_status(session_id, project=workflow_project))[
                "status"
            ]
            == "waiting"
            else None
        )
    )
    assert sessions.load(workflow_project, session_id)["waiting_for"] == [None]

    resumed = resume_workflow(
        session_id,
        _answer(workflow_project, waiting, "finish"),
        project=workflow_project,
        checkpoint_id=waiting["checkpoint_id"],
        detach=True,
    )
    assert resumed["status"] == "running"
    _until(
        lambda: (
            workflow_status(session_id, project=workflow_project)["status"]
            == "completed"
        )
    )
    assert sessions.log_path(workflow_project, session_id).is_file()


def test_a_detached_resume_checks_the_checkpoint_first(
    workflow_project: Project,
) -> None:
    started = start_workflow("count-steps", {"count": 2}, project=workflow_project)
    with pytest.raises(ValidationError, match="checkpoint has changed"):
        resume_workflow(
            started["workflow_session_id"],
            _answer(workflow_project, started),
            project=workflow_project,
            checkpoint_id="stale",
            detach=True,
        )


def test_a_session_whose_runner_died_reports_failed(workflow_project: Project) -> None:
    started = start_workflow("count-steps", {"count": 2}, project=workflow_project)
    session_id = started["workflow_session_id"]
    process = subprocess.Popen(["true"])
    process.wait()
    sessions.update(workflow_project, session_id, status="running", pid=process.pid)

    status = workflow_status(session_id, project=workflow_project)
    assert status["status"] == "failed"
    assert "ended unexpectedly" in status["error"]
    # The checkpoint is intact: a new runner reports what it waits for.
    assert run_session(session_id, project=workflow_project)["status"] == "waiting"


def test_a_registered_session_starts_when_its_runner_runs(
    workflow_project: Project,
) -> None:
    sessions.register(
        workflow_project, "count-steps:" + "a" * 32, "count-steps", {"count": 1}
    )
    status = workflow_status("count-steps:" + "a" * 32, project=workflow_project)
    assert status["status"] == "queued"
    result = run_session("count-steps:" + "a" * 32, project=workflow_project)
    assert result["status"] == "waiting"


def test_sessions_from_the_shared_database_still_resume(
    workflow_project: Project,
) -> None:
    started = start_workflow("count-steps", {"count": 2}, project=workflow_project)
    session_id = started["workflow_session_id"]
    own = checkpoint_database(workflow_project, session_id)
    shutil.move(own, checkpoint_database(workflow_project))
    for suffix in ("-wal", "-shm"):
        if os.path.exists(f"{own}{suffix}"):
            shutil.move(
                f"{own}{suffix}", f"{checkpoint_database(workflow_project)}{suffix}"
            )

    assert checkpoint_database(workflow_project, session_id) == checkpoint_database(
        workflow_project
    )
    status = workflow_status(session_id, project=workflow_project)
    assert status["checkpoint_id"] == started["checkpoint_id"]
    done = resume_workflow(
        session_id,
        _answer(workflow_project, started, "finish"),
        project=workflow_project,
        checkpoint_id=status["checkpoint_id"],
    )
    assert done["status"] == "completed"


def test_sessions_list_by_parent(workflow_project: Project) -> None:
    parent = start_workflow("count-steps", project=workflow_project)
    child = start_workflow(
        "count-steps",
        project=workflow_project,
        parent=parent["workflow_session_id"],
        label="e1",
    )
    children = sessions.sessions(workflow_project, parent=parent["workflow_session_id"])
    assert [entry["workflow_session_id"] for entry in children] == [
        child["workflow_session_id"]
    ]
    assert children[0]["label"] == "e1"
    assert len(sessions.events(workflow_project)) >= 6


def test_a_rejected_detached_answer_leaves_the_session_waiting(
    workflow_project: Project,
) -> None:
    started = start_workflow("count-steps", {"count": 2}, project=workflow_project)
    session_id = started["workflow_session_id"]
    sessions.update(workflow_project, session_id, status="running", pid=None)
    with pytest.raises(ValidationError, match="checkpoint has changed"):
        run_session(
            session_id,
            project=workflow_project,
            response=_answer(workflow_project, started),
            checkpoint_id="stale",
        )
    assert sessions.load(workflow_project, session_id)["status"] == "waiting"
