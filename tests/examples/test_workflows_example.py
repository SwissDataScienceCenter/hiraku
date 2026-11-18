from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner

from hiraku.cli import main
from hiraku.project import Project
from hiraku.tracking.leaderboard import Leaderboard
from hiraku.workflows.langgraph import resume_workflow as _resume_workflow
from hiraku.workflows.langgraph import start_workflow, workflow_status


def resume_workflow(session_id, response, *, project):
    status = workflow_status(session_id, project=project)
    return _resume_workflow(
        session_id, response, project=project, checkpoint_id=status["checkpoint_id"]
    )


def invoke(runner: CliRunner, arguments: list[str], payload: Any = None) -> Any:
    result = runner.invoke(
        main, arguments, input=None if payload is None else json.dumps(payload)
    )
    assert result.exit_code == 0, result.output
    return result


def start(runner: CliRunner, workflow: str, payload: dict[str, Any]) -> dict[str, Any]:
    result = invoke(
        runner, ["workflow", "start", workflow, "--arguments-file", "-"], payload
    )
    response = json.loads(result.output)
    return response


@pytest.fixture
def runner(tmp_path: Path, monkeypatch) -> CliRunner:
    project = tmp_path / "workflows"
    project.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=project, check=True)
    monkeypatch.chdir(project)
    selected = CliRunner()
    invoke(selected, ["init", "."])
    workflows = project / "hiraku" / "workflows"
    assert (workflows / "research" / "workflow.py").is_file()
    return selected


def test_research_is_listed_with_the_langgraph_cli(
    runner: CliRunner,
) -> None:
    listed = invoke(runner, ["workflow", "list"]).output
    assert "collaborative" in listed
    assert "research" in listed


def test_research_setup_accepts_project_context(runner: CliRunner) -> None:
    project = Project.discover()
    started = start_workflow(
        "research", {"command": ["python", "train.py"]}, project=project
    )
    assert started["status"] == "waiting"
    assert started["interrupts"][0]["value"]["step"] == "setup"

    project.vault.create("project-setup", type="context")
    Leaderboard.create(project, "runs", {"type": "csv", "path": "runs.csv"})
    resumed = resume_workflow(
        started["workflow_session_id"], {"event": "set_up"}, project=project
    )
    assert resumed["status"] == "waiting"
    assert resumed["interrupts"][0]["value"]["step"] == "draft"

    task = project.vault.create(
        "task", type="task", metrics=[{"name": "loss", "direction": "minimize"}]
    )
    session = started["workflow_session_id"]
    designed = resume_workflow(session, {"record_id": task.id}, project=project)
    assert designed["interrupts"][0]["value"]["step"] == "design"

    implementation = resume_workflow(
        session,
        {
            "experiments": [
                {
                    "record_id": "baseline",
                    "summary": "Baseline",
                    "hypothesis": "Loss falls",
                    "expected": "Lower loss",
                    "change": "Train a model",
                }
            ]
        },
        project=project,
    )
    assert implementation["interrupts"][0]["value"]["step"] == "implement"
    experiment = project.vault.load("baseline")
    assert experiment.parent_id == task.id
    assert experiment.type == "experiment"
    assert experiment.id == "baseline"

    subprocess.run(["git", "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "commit", "--allow-empty", "-m", "baseline"], check=True)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    launch = resume_workflow(session, {"commit": commit}, project=project)
    assert launch["interrupts"][0]["value"]["step"] == "launch"

    waiting = resume_workflow(session, {"event": "launched"}, project=project)
    assert waiting["interrupts"][0]["value"]["step"] == "wait"
    (project.root / "runs.csv").write_text(
        f"id,record_id,commit,metric.loss\nrun-1,{experiment.id},{commit},0.5\n"
    )
    analysis = resume_workflow(session, {"event": "checked"}, project=project)
    assert analysis["interrupts"][0]["value"]["step"] == "analyze"
    triage = resume_workflow(
        session,
        {"verdict": "supports", "conclusion": "run-1: loss 0.5"},
        project=project,
    )
    assert triage["interrupts"][0]["value"]["step"] == "triage"
    completed = resume_workflow(
        session, {"decision": "stop", "reason": "Done"}, project=project
    )
    assert completed["status"] == "completed"
    assert "run-1" in completed["result"]


def test_research_accepts_task_name(runner: CliRunner) -> None:
    project = Project.discover()
    project.vault.create("project-setup", type="context")
    Leaderboard.create(project, "runs", {"type": "csv", "path": "runs.csv"})
    task = project.vault.create(
        "task", type="task", metrics=[{"name": "loss", "direction": "minimize"}]
    )
    started = start_workflow(
        "research",
        {"task": "task", "command": ["python", "train.py"]},
        project=project,
    )
    interrupt = started["interrupts"][0]["value"]
    assert interrupt["step"] == "design"
    assert interrupt["data"]["task"] == task.id
