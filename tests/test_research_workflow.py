from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from click.testing import CliRunner

from hiraku.cli import main
from hiraku.job import Status, Submission
from hiraku.project import Project
from hiraku.tracking.leaderboard import Leaderboard
from hiraku.workflows import sessions
from hiraku.workflows.langgraph import add_hypothesis, start_workflow, workflow_status
from hiraku.workflows.langgraph import resume_workflow as _resume_workflow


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
        session, {"experiments": [_plan()]}, project=project
    )
    assert implementation["interrupts"][0]["value"]["step"] == "implement"
    experiment = project.vault.load("baseline")
    assert experiment.parent_id == task.id
    assert experiment.type == "experiment"
    assert experiment.id == "baseline"

    commit = _commit("baseline")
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
    interrupt = _value(_start(_project(), task="task"))
    assert interrupt["step"] == "design"
    assert interrupt["data"]["task"] == "task"


def test_research_does_not_pick_an_existing_task_implicitly(
    runner: CliRunner,
) -> None:
    # Without a `task` argument research drafts one, even when a task exists.
    assert _step(_start(_project())) == "draft"


def _value(response: dict[str, Any]) -> dict[str, Any]:
    return response["interrupts"][0]["value"]


def _step(response: dict[str, Any]) -> str:
    return _value(response)["step"]


def _commit(message: str) -> str:
    subprocess.run(["git", "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "commit", "--allow-empty", "-m", message], check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


SOURCES = ["model knowledge"]
LOSS = {"run_id": "run-1", "metric": "loss", "value": 0.5}


def _project(*leaderboards: str) -> Project:
    """A project with its setup context, CSV leaderboards and a `task` on loss."""
    project = Project.discover()
    project.vault.create("project-setup", type="context")
    for name in ("runs", *leaderboards):
        Leaderboard.create(project, name, {"type": "csv", "path": f"{name}.csv"})
    project.vault.create(
        "task", type="task", metrics=[{"name": "loss", "direction": "minimize"}]
    )
    return project


def _start(project: Project, **arguments: Any) -> dict[str, Any]:
    arguments = {"command": ["python", "train.py"], **arguments}
    return start_workflow("research", arguments, project=project)


def _autonomous_study(**options: Any) -> tuple[Project, str, dict[str, Any]]:
    project = _project()
    options = {"reviews": ["design", "code", "result", "acceptance"], **options}
    started = _start(project, task="task", autonomous=True, **options)
    return project, started["workflow_session_id"], started


def _plan(record_id: str = "baseline") -> dict[str, str]:
    return {
        "record_id": record_id,
        "summary": record_id.title(),
        "hypothesis": "Loss falls",
        "expected": "Lower loss",
        "change": "Train a model",
    }


def _design(project: Project, session: str, *names: str) -> dict[str, Any]:
    return resume_workflow(
        session,
        {"experiments": [_plan(name) for name in names or ("baseline",)]},
        project=project,
    )


def _finding(claim: str = "No control.", **fields: Any) -> dict[str, Any]:
    return {"claim": claim, "evidence": "See the plan.", **fields}


def _verdict(record_id: str, decision: str = "approve", *findings: dict[str, Any]):
    return {"record_id": record_id, "decision": decision, "findings": list(findings)}


def _design_review(
    project: Project, session: str, *verdicts: dict[str, Any]
) -> dict[str, Any]:
    return resume_workflow(
        session, {"verdicts": list(verdicts), "sources": SOURCES}, project=project
    )


def _approve_design(project: Project, session: str) -> dict[str, Any]:
    _design(project, session)
    return _design_review(project, session, _verdict("baseline"))


def _implement(
    project: Project, session: str, message: str
) -> tuple[dict[str, Any], str]:
    sha = _commit(message)
    response = resume_workflow(
        session,
        {
            "commit": sha,
            "smoke_command": "python train.py --steps 2",
            "smoke_output": "loss 1.0",
        },
        project=project,
    )
    return response, sha


def _to_code_review(project: Project, session: str) -> tuple[dict[str, Any], str]:
    _approve_design(project, session)
    return _implement(project, session, "baseline")


def _approve_code(project: Project, session: str) -> dict[str, Any]:
    return resume_workflow(session, {"decision": "approve"}, project=project)


def _write_runs(project: Project, *rows: str) -> None:
    (project.root / "runs.csv").write_text(
        "id,record_id,commit,metric.loss\n" + "".join(f"{row}\n" for row in rows)
    )


def _analyze(
    project: Project, session: str, sha: str, record: str = "baseline"
) -> dict[str, Any]:
    """Launch, record one run of `sha` with loss 0.5, and send the analysis."""
    run = "run-1" if record == "baseline" else f"run-{record}"
    resume_workflow(session, {"event": "launched"}, project=project)
    _write_runs(project, f"{run},{record},{sha},0.5")
    resume_workflow(session, {"event": "checked"}, project=project)
    analysis = {"verdict": "supports", "conclusion": f"{run}: loss 0.5"}
    return resume_workflow(session, analysis, project=project)


def _to_result_review(project: Project, session: str) -> str:
    response, sha = _to_code_review(project, session)
    assert _step(response) == "review_code"
    _approve_code(project, session)
    assert _step(_analyze(project, session, sha)) == "review_result"
    return sha


def _result_review(
    project: Project,
    session: str,
    decision: str = "approve",
    *findings: dict[str, Any],
    own_verdict: str = "supports",
    evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    response = {
        "own_verdict": own_verdict,
        "decision": decision,
        "findings": list(findings),
        "sources": SOURCES,
        "evidence": [LOSS] if evidence is None else evidence,
    }
    return resume_workflow(session, response, project=project)


def _answer(
    project: Project, session: str, id_: str, action: str, **fields: Any
) -> dict[str, Any]:
    return resume_workflow(
        session,
        {"responses": [{"id": id_, "action": action, "note": "Because."}], **fields},
        project=project,
    )


def _rule(
    project: Project, session: str, id_: str, ruling: str, *evidence: dict[str, Any]
) -> dict[str, Any]:
    return resume_workflow(
        session,
        {
            "rulings": [{"finding_id": id_, "ruling": ruling, "reason": "Weighed."}],
            "sources": SOURCES,
            "evidence": list(evidence),
        },
        project=project,
    )


def _dispute_until_meta(project: Project, session: str) -> dict[str, Any]:
    """Design review, a disputed answer, and a reviewer that keeps the finding."""
    _design(project, session)
    fixing = _design_review(project, session, _verdict("baseline", "fix", _finding()))
    assert _step(fixing) == "fix"
    again = _answer(project, session, "design-1.1", "dispute")
    assert _step(again) == "review_design"
    return _design_review(
        project,
        session,
        _verdict("baseline", "fix", _finding(continues="design-1.1")),
    )


def test_design_is_reviewed_by_default(runner: CliRunner) -> None:
    project = _project()
    started = _start(project, task="task", autonomous=True)
    reviewing = _design(project, started["workflow_session_id"])
    assert _step(reviewing) == "review_design"
    assert project.vault.load("baseline").review_stages == [
        "design",
        "result",
        "acceptance",
    ]


def test_only_the_result_and_the_study_are_reviewed_when_chosen(
    runner: CliRunner,
) -> None:
    project, session, started = _autonomous_study(reviews=["result", "acceptance"])
    assert _step(started) == "design"
    # No design review: straight to implementation, and no review stage in the way.
    implementing = _design(project, session)
    assert _step(implementing) == "implement"
    launch, sha = _implement(project, session, "baseline")
    assert _step(launch) == "launch"
    assert project.vault.load("baseline").review_stages == ["result", "acceptance"]
    result = _analyze(project, session, sha)
    assert _step(result) == "review_result"
    assert _step(_result_review(project, session)) == "triage"
    resume_workflow(session, {"decision": "stop", "reason": "Done"}, project=project)
    accepting = resume_workflow(session, {"report": "baseline: 0.5"}, project=project)
    assert _step(accepting) == "acceptance_review"
    experiment = project.vault.load("baseline")
    assert [item["kind"] for item in experiment.reviews] == ["result"]


def _save_job(project: Project, record_id: str, state: str, minute: int) -> str:
    when = datetime(2026, 11, 30, 10, minute, tzinfo=UTC)
    status = Status(state=state, time=None, exit_code=None, message=None, metadata=None)
    entry = Submission(
        id=str(uuid4()),
        record_id=record_id,
        submitted_at=when,
        observed_at=when,
        executor="local-detached",
        executor_url=None,
        executor_work_directory=".",
        native_id="1",
        spec={"executable": "python"},
        status=status,
    )
    entry.save(project)
    return entry.id


def test_wait_lists_the_jobs_to_wait_for(runner: CliRunner) -> None:
    # The agent blocks on `hiraku job wait` instead of polling turn after turn.
    project, session, _ = _autonomous_study(reviews=[])
    _design(project, session)
    _implement(project, session, "baseline")
    earlier = _save_job(project, "baseline", "COMPLETED", 1)
    latest = _save_job(project, "baseline", "QUEUED", 2)
    _save_job(project, "other", "QUEUED", 3)
    waiting = resume_workflow(session, {"event": "launched"}, project=project)
    jobs = _value(waiting)["data"]["jobs"]
    assert {key: [job["job_id"] for job in value] for key, value in jobs.items()} == {
        "baseline": [latest, earlier]
    }
    pending = resume_workflow(session, {"event": "checked"}, project=project)
    assert "hiraku job wait" in _value(pending)["feedback"]


def test_wait_names_runs_that_do_not_carry_the_experiment_commit(
    runner: CliRunner,
) -> None:
    # A tracking source that does not record the commit (for example a W&B script
    # without `hiraku.commit`): the runs finish but never match the experiment.
    project, session, _ = _autonomous_study(reviews=[])
    _design(project, session)
    _, sha = _implement(project, session, "baseline")
    waiting = resume_workflow(session, {"event": "launched"}, project=project)
    assert _step(waiting) == "wait"
    assert _value(waiting)["data"]["runs_left_out"] == {}
    _write_runs(project, "run-1,baseline,,0.5")
    stuck = resume_workflow(session, {"event": "checked"}, project=project)
    assert _step(stuck) == "wait"
    assert "run-1" in _value(stuck)["feedback"]
    assert "hiraku.commit" in _value(stuck)["feedback"]
    assert _value(stuck)["data"]["runs_left_out"] == {
        "baseline": [{"run_id": "run-1", "commit": None}]
    }
    # With the commit recorded the same experiment goes on to the analysis.
    _write_runs(project, f"run-1,baseline,{sha},0.5")
    analyzing = resume_workflow(session, {"event": "checked"}, project=project)
    assert _step(analyzing) == "analyze"


def test_steps_that_run_code_carry_the_project_setup(runner: CliRunner) -> None:
    # Only the `project-setup` context says how runs are launched and checked
    # (for example a scheduler and its log files); an agent in a long or resumed
    # session may no longer have it in view, so these steps carry it.
    project, session, _ = _autonomous_study(reviews=[])
    setup = project.vault.load("project-setup")
    setup.markdown = "Submit with slurm/submit.sh; read logs/<job-id>.log."
    project.vault.save(setup, overwrite=True)
    implementing = _design(project, session)
    assert _step(implementing) == "implement"
    launching, _ = _implement(project, session, "baseline")
    assert _step(launching) == "launch"
    waiting = resume_workflow(session, {"event": "launched"}, project=project)
    assert _step(waiting) == "wait"
    for response in (implementing, launching, waiting):
        assert "slurm/submit.sh" in _value(response)["data"]["project_setup"]


def test_wait_does_not_blame_runs_of_an_earlier_commit(runner: CliRunner) -> None:
    # A run of an earlier commit (for example before a review fix) has a commit;
    # it is ignored while the run of the current commit is pending, and the
    # agent is not told to send `failed`, which would spend a repair.
    project, session, _ = _autonomous_study(reviews=[])
    _design(project, session)
    _, sha = _implement(project, session, "baseline")
    resume_workflow(session, {"event": "launched"}, project=project)
    _write_runs(project, "run-old,baseline,deadbeef,0.4")
    pending = resume_workflow(session, {"event": "checked"}, project=project)
    assert _step(pending) == "wait"
    assert "run-old" in _value(pending)["feedback"]
    assert "earlier commit" in _value(pending)["feedback"]
    assert "send `failed`" not in _value(pending)["feedback"]
    assert _value(pending)["data"]["runs_left_out"] == {
        "baseline": [{"run_id": "run-old", "commit": "deadbeef"}]
    }
    _write_runs(project, "run-old,baseline,deadbeef,0.4", f"run-1,baseline,{sha},0.5")
    analyzing = resume_workflow(session, {"event": "checked"}, project=project)
    assert _step(analyzing) == "analyze"
    assert [item["run_id"] for item in _value(analyzing)["data"]["runs"]] == ["run-1"]


def test_reviews_option_defaults_and_validation(runner: CliRunner) -> None:
    from hiraku.resources.workflows.research.workflow import ResearchInput

    assert ResearchInput(command=["x"]).reviews == ["design", "result", "acceptance"]
    with pytest.raises(ValueError):
        ResearchInput(command=["x"], reviews=["style"])


def test_an_autonomous_study_without_reviews_runs_straight_through(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study(reviews=[])
    _design(project, session)
    _, sha = _implement(project, session, "baseline")
    triage = _analyze(project, session, sha)
    assert _step(triage) == "triage"
    done = resume_workflow(
        session, {"decision": "stop", "reason": "Done"}, project=project
    )
    # No acceptance review, so no summary step either.
    assert done["status"] == "completed"


def test_the_study_ends_after_the_result_review_without_acceptance(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study(reviews=["result"])
    _design(project, session)
    _, sha = _implement(project, session, "baseline")
    _analyze(project, session, sha)
    assert _step(_result_review(project, session)) == "triage"
    done = resume_workflow(
        session, {"decision": "stop", "reason": "Done"}, project=project
    )
    assert done["status"] == "completed"


def test_autonomous_study_reviews_design_code_and_result(runner: CliRunner) -> None:
    project, session, started = _autonomous_study()
    assert _step(started) == "design"
    assert "do not wait for the user" in _value(started)["instruction"]

    reviewing = _design(project, session)
    assert _step(reviewing) == "review_design"
    assert "tracking.run.read" in _value(reviewing)["required_capabilities"]
    implementing = _design_review(project, session, _verdict("baseline"))
    assert _step(implementing) == "implement"
    assert _value(implementing)["data"]["smoke_test_required"] is True

    sha = _commit("baseline")
    missing = resume_workflow(session, {"commit": sha}, project=project)
    assert _step(missing) == "implement"
    assert "smoke test" in _value(missing)["feedback"]
    code = resume_workflow(
        session,
        {"commit": sha, "smoke_command": "python train.py", "smoke_output": "ok"},
        project=project,
    )
    assert _step(code) == "review_code"
    assert _value(code)["data"]["diff"].endswith(f"{sha}")
    assert _step(_approve_code(project, session)) == "launch"
    result = _analyze(project, session, sha)
    assert _step(result) == "review_result"
    data = _value(result)["data"]
    assert data["runs"][0]["commit"] == sha
    assert {"job_id", "timestamp", "duration", "url", "raw"} <= set(data["runs"][0])
    assert _step(_result_review(project, session)) == "triage"
    summarizing = resume_workflow(
        session, {"decision": "stop", "reason": "Done"}, project=project
    )
    assert _step(summarizing) == "summarize"
    accepting = resume_workflow(session, {"report": "baseline: 0.5"}, project=project)
    assert _step(accepting) == "acceptance_review"
    completed = resume_workflow(
        session,
        {"outcome": "accept", "sources": SOURCES, "evidence": [LOSS]},
        project=project,
    )
    assert completed["status"] == "completed"
    experiment = project.vault.load("baseline")
    assert [item["kind"] for item in experiment.reviews] == [
        "design",
        "code",
        "result",
    ]
    task = project.vault.load("task")
    assert task.report == "baseline: 0.5"
    assert task.acceptance == {"outcome": "accept", "caveats": []}


def test_design_review_revises_in_place_and_keeps_approved_siblings(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study()
    _design(project, session, "a", "b")
    fixing = _design_review(
        project,
        session,
        _verdict("a"),
        _verdict("b", "fix", _finding(affects="design")),
    )
    assert _step(fixing) == "fix"
    assert {"a", "b"} <= {record.id for record in project.vault.list()}
    assert project.vault.load("a").design_review == "approved"
    assert _value(fixing)["data"]["findings"][0]["id"] == "design-1.1"

    unchanged = _answer(project, session, "design-1.1", "done")
    assert _step(unchanged) == "fix"
    assert "nothing observable changed" in _value(unchanged)["feedback"]

    amended = {**_plan("b"), "change": "Train a model with a control"}
    reviewing = _answer(project, session, "design-1.1", "done", plan=amended)
    assert _step(reviewing) == "review_design"
    assert [item["id"] for item in _value(reviewing)["data"]["experiments"]] == ["b"]
    assert "control" in str(project.vault.load("b").markdown)
    # The rejected round stays on the record.
    assert [item["kind"] for item in project.vault.load("b").reviews] == [
        "design",
        "response",
    ]


def test_review_findings_need_a_blocking_one_to_fix(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    _design(project, session)
    bare = _design_review(project, session, _verdict("baseline", "fix"))
    assert _step(bare) == "review_design"
    assert "blocking finding" in _value(bare)["error"]
    minor = _design_review(
        project,
        session,
        _verdict("baseline", "approve", _finding("Name is vague.", severity="minor")),
    )
    assert _step(minor) == "implement"
    assert project.vault.load("baseline").limitations[0]["claim"] == "Name is vague."


def test_unfixable_design_finding_concludes_without_running(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    _design(project, session)
    summarizing = _design_review(
        project,
        session,
        _verdict("baseline", "fix", _finding("Untestable.", unfixable=True)),
    )
    # Nothing ran: no triage, and the study moves to its summary.
    assert _step(summarizing) == "summarize"
    experiment = project.vault.load("baseline")
    assert experiment.verdict == "inconclusive"
    assert experiment.conclusion.startswith("Not run: design did not pass review.")
    assert experiment.triage == "stop"
    assert experiment.review_failed["stage"] == "design"
    assert experiment.review_failed["findings"][0]["claim"] == "Untestable."


def test_meta_review_rules_when_author_and_reviewer_do_not_converge(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study()
    meta = _dispute_until_meta(project, session)
    assert _step(meta) == "meta_review"
    data = _value(meta)["data"]
    assert data["open_findings"][0]["continues"] == "design-1.1"
    assert data["task"]["id"] == "task"
    assert data["tree"][0]["id"] == "baseline"
    assert "project_setup" in data

    wrong = _rule(project, session, "design-9.9", "overrule")
    assert _step(wrong) == "meta_review"
    implementing = _rule(project, session, "design-2.1", "overrule")
    assert _step(implementing) == "implement"
    experiment = project.vault.load("baseline")
    assert experiment.design_review == "approved"
    assert experiment.approved_by == {"design": "meta_review"}
    assert experiment.disputed is True
    assert [item["kind"] for item in experiment.reviews][-1] == "meta"


def test_meta_review_sustained_finding_concludes_the_experiment(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study()
    _dispute_until_meta(project, session)
    summarizing = _rule(project, session, "design-2.1", "sustain")
    assert _step(summarizing) == "summarize"
    experiment = project.vault.load("baseline")
    assert experiment.conclusion.startswith("Not run: design did not pass review.")
    assert experiment.triage == "stop"


def test_exhausted_rounds_go_to_meta_review(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study(review_rounds=1)
    _design(project, session)
    _design_review(project, session, _verdict("baseline", "fix", _finding()))
    amended = {**_plan(), "change": "Add a control"}
    _answer(project, session, "design-1.1", "done", plan=amended)
    meta = _design_review(project, session, _verdict("baseline", "fix", _finding()))
    assert _step(meta) == "meta_review"
    limited = _rule(project, session, "design-2.1", "limitation")
    assert _step(limited) == "implement"
    assert project.vault.load("baseline").limitations[0]["source"] == "meta_review"


def test_code_review_fix_returns_to_review_with_a_new_commit(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study()
    code, _ = _to_code_review(project, session)
    assert _step(code) == "review_code"
    fixing = resume_workflow(
        session,
        {
            "decision": "fix",
            "findings": [_finding("Leaks evaluation data.", affects="code")],
        },
        project=project,
    )
    assert _step(fixing) == "fix"
    assert _value(fixing)["data"]["diff"].startswith("git diff")
    sha = _commit("baseline fixed")
    missing = _answer(project, session, "code-1.1", "done", commit=sha)
    assert "smoke test" in _value(missing)["feedback"]
    again = _answer(
        project,
        session,
        "code-1.1",
        "done",
        commit=sha,
        smoke_command="python train.py",
        smoke_output="ok",
    )
    assert _step(again) == "review_code"
    assert project.vault.load("baseline").commit == sha


def test_unfixable_result_finding_still_allows_a_follow_up(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    _to_result_review(project, session)
    triage = _result_review(
        project,
        session,
        "fix",
        _finding("One seed cannot settle it.", unfixable=True, affects="runs"),
    )
    assert _step(triage) == "triage"
    assert _value(triage)["data"]["can_follow_up"] is True
    assert _value(triage)["data"]["experiment"]["review_failed"]["stage"] == "result"
    experiment = project.vault.load("baseline")
    # The analysis stands as a provisional result, marked for a person to check.
    assert experiment.verdict == "supports"
    assert experiment.conclusion == "run-1: loss 0.5"
    assert experiment.result_review == "failed"
    assert experiment.review_failed == {
        "stage": "result",
        "reason": "No fix can resolve it",
        "findings": [{"id": "result-1.1", "claim": "One seed cannot settle it."}],
    }
    follow_up = resume_workflow(
        session, {"decision": "follow-up", "reason": "Add seeds"}, project=project
    )
    assert _step(follow_up) == "design"


def test_provisional_result_is_disclosed_to_summary_and_acceptance(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study()
    _to_result_review(project, session)
    _result_review(
        project,
        session,
        "fix",
        _finding("One seed cannot settle it.", unfixable=True, affects="runs"),
    )
    summarizing = resume_workflow(
        session, {"decision": "stop", "reason": "Enough"}, project=project
    )
    assert _step(summarizing) == "summarize"
    data = _value(summarizing)["data"]
    assert data["provisional"] == [
        {
            "id": "baseline",
            "verdict": "supports",
            "stage": "result",
            "reason": "No fix can resolve it",
            "findings": [{"id": "result-1.1", "claim": "One seed cannot settle it."}],
        }
    ]
    assert data["best_results"][0]["provisional"] is True
    assert data["tree"][0]["review_failed"]["stage"] == "result"


def test_approval_after_a_reopen_clears_a_failed_review() -> None:
    from hiraku.record import Record
    from hiraku.resources.workflows.research.workflow import _approve

    experiment = Record(
        id="baseline",
        type="experiment",
        verdict="supports",
        conclusion="run-1: loss 0.5",
        review_failed={"stage": "result", "reason": "x", "findings": []},
    )
    _approve(experiment, "result", "reviewer")
    assert experiment.review_failed is None
    assert experiment.result_review == "approved"


def test_result_review_cites_values_that_the_data_confirms(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    _to_result_review(project, session)
    wrong = _result_review(project, session, evidence=[{**LOSS, "value": 0.1}])
    assert _step(wrong) == "review_result"
    assert "not 0.1" in _value(wrong)["feedback"]
    none = _result_review(project, session, evidence=[])
    assert "Cite the run values" in _value(none)["feedback"]
    assert _step(_result_review(project, session)) == "triage"


def test_result_fix_routes_on_what_changed(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study(review_rounds=3)
    sha = _to_result_review(project, session)
    finding = _finding("The conclusion overreaches.", affects="analysis")
    _result_review(project, session, "fix", finding)

    # A revised conclusion goes back to the result review.
    revised = _answer(
        project,
        session,
        "result-1.1",
        "done",
        verdict="inconclusive",
        conclusion="run-1: loss 0.5, one run",
    )
    assert _step(revised) == "review_result"
    assert _value(revised)["data"]["analysis"]["verdict"] == "inconclusive"

    # A new run for the same commit restarts the analysis.
    _result_review(project, session, "fix", {**finding, "affects": "runs"})
    _write_runs(project, f"run-1,baseline,{sha},0.5", f"run-2,baseline,{sha},0.6")
    analyzing = _answer(project, session, "result-2.1", "done")
    assert _step(analyzing) == "analyze"
    assert len(_value(analyzing)["data"]["runs"]) == 2

    # A run that is declared invalid is dropped, with its reason kept.
    reviewing = resume_workflow(
        session, {"verdict": "supports", "conclusion": "two runs"}, project=project
    )
    assert _step(reviewing) == "review_result"
    diverged = _finding("run-2 diverged.", affects="runs")
    run_2 = {"run_id": "run-2", "metric": "loss", "value": 0.6}
    _result_review(project, session, "fix", diverged, evidence=[run_2])
    analyzing = _answer(
        project,
        session,
        "result-3.1",
        "done",
        excluded_runs=[{"run_id": "run-2", "reason": "Diverged at step 3"}],
    )
    assert _step(analyzing) == "analyze"
    assert [item["run_id"] for item in _value(analyzing)["data"]["runs"]] == ["run-1"]
    resume_workflow(
        session, {"verdict": "supports", "conclusion": "run-1 only"}, project=project
    )
    visible = _result_review(project, session)
    assert _step(visible) == "triage"


def test_excluded_runs_stay_visible_to_the_result_review(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    sha = _to_result_review(project, session)
    _write_runs(project, f"run-1,baseline,{sha},0.5", "run-old,baseline,deadbeef,0.1")
    _result_review(
        project, session, "fix", _finding("Check the other run.", affects="runs")
    )
    reviewing = _answer(project, session, "result-1.1", "dispute")
    data = _value(reviewing)["data"]
    assert [item["run_id"] for item in data["excluded_runs"]] == ["run-old"]
    assert data["excluded_runs"][0]["reason"].startswith("commit differs")


def test_disputed_result_finding_that_stays_open_goes_to_meta_review(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study()
    _to_result_review(project, session)
    finding = _finding("The metric looks broken.", affects="code")
    _result_review(project, session, "fix", finding)
    again = _answer(project, session, "result-1.1", "dispute")
    assert _step(again) == "review_result"
    meta = _result_review(
        project, session, "fix", {**finding, "continues": "result-1.1"}
    )
    assert _step(meta) == "meta_review"
    assert _value(meta)["data"]["runs"][0]["run_id"] == "run-1"
    triage = _rule(project, session, "result-2.1", "sustain", LOSS)
    assert _step(triage) == "triage"
    experiment = project.vault.load("baseline")
    assert experiment.verdict == "supports"
    assert experiment.review_failed["reason"] == "The meta review sustained"
    assert experiment.disputed is True


def test_frozen_fields_and_scope_guard_during_a_fix(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    _to_result_review(project, session)
    _result_review(project, session, "fix", _finding("Weak.", affects="analysis"))

    experiment = project.vault.load("baseline")
    experiment.hypothesis = "Loss falls faster"
    project.vault.save(experiment, overwrite=True)
    frozen = _answer(project, session, "result-1.1", "dispute")
    assert _step(frozen) == "fix"
    assert "frozen" in _value(frozen)["feedback"]
    assert project.vault.load("baseline").hypothesis == "Loss falls"

    task = project.vault.load("task")
    task.metrics = [{"name": "loss", "direction": "maximize"}]
    project.vault.save(task, overwrite=True)
    asked = _answer(project, session, "result-1.1", "dispute")
    assert _step(asked) == "researcher"
    assert _value(asked)["data"]["question"]["records"] == ["task"]
    assert _value(asked)["data"]["question"]["reason"] == "scope"


def test_a_frozen_summary_is_restored_so_the_fix_can_go_on(
    runner: CliRunner,
) -> None:
    # The summary is part of the frozen plan; leaving the edit in place would
    # fail the same check on every later answer.
    project, session, _ = _autonomous_study()
    _to_result_review(project, session)
    _result_review(project, session, "fix", _finding("Weak.", affects="analysis"))
    experiment = project.vault.load("baseline")
    original = experiment.summary
    experiment.summary = "A different idea"
    project.vault.save(experiment, overwrite=True)
    frozen = _answer(project, session, "result-1.1", "dispute")
    assert _step(frozen) == "fix"
    assert "frozen" in _value(frozen)["feedback"]
    assert project.vault.load("baseline").summary == original
    again = _answer(project, session, "result-1.1", "dispute")
    assert "frozen" not in _value(again).get("feedback", "")
    assert _step(again) == "review_result"


def test_several_leaderboards_are_a_setup_problem(runner: CliRunner) -> None:
    value = _value(_start(_project("other")))
    assert value["step"] == "setup"
    assert any("several leaderboards" in item for item in value["data"]["problems"])


def test_the_leaderboard_argument_selects_where_runs_are_read(
    runner: CliRunner,
) -> None:
    project = _project("other")
    started = _start(
        project, task="task", autonomous=True, reviews=[], leaderboard="other"
    )
    session = started["workflow_session_id"]
    assert _step(started) == "design"
    _design(project, session)
    _, sha = _implement(project, session, "baseline")
    resume_workflow(session, {"event": "launched"}, project=project)
    _write_runs(project, f"run-elsewhere,baseline,{sha},0.9")
    (project.root / "other.csv").write_text(
        f"id,record_id,commit,metric.loss\nrun-chosen,baseline,{sha},0.5\n"
    )
    analyzing = resume_workflow(session, {"event": "checked"}, project=project)
    assert _step(analyzing) == "analyze"
    assert [item["run_id"] for item in _value(analyzing)["data"]["runs"]] == [
        "run-chosen"
    ]


def test_an_unknown_leaderboard_is_a_setup_problem(runner: CliRunner) -> None:
    value = _value(_start(_project(), leaderboard="missing"))
    assert value["step"] == "setup"
    assert any("'missing' does not exist" in item for item in value["data"]["problems"])


def test_a_concluded_sibling_is_not_reviewed_again(runner: CliRunner) -> None:
    from hiraku.resources.workflows.research.workflow import _batch

    project = Project.discover()
    project.vault.create("task", type="task")
    project.vault.create(
        "a",
        type="experiment",
        parent_id="task",
        review_failed={"stage": "design", "reason": "Unfixable", "findings": []},
    )
    project.vault.create("b", type="experiment", parent_id="task")
    project.vault.create("c", type="experiment", parent_id="task")
    batch = _batch({"current": "b"}, project)
    assert [item.id for item in batch] == ["b", "c"]


def test_nan_metrics_can_be_cited_as_evidence() -> None:
    from hiraku.resources.workflows.research.workflow import (
        Evidence,
        _check_evidence,
    )

    nan = float("nan")
    data = [{"runs": [{"run_id": "r1", "metrics": {"loss": nan}}], "excluded_runs": []}]
    assert (
        _check_evidence([Evidence(run_id="r1", metric="loss", value=nan)], data) == ""
    )
    assert "not" in _check_evidence(
        [Evidence(run_id="r1", metric="loss", value=0.5)], data
    )


def test_a_malformed_sequence_does_not_break_the_tree(runner: CliRunner) -> None:
    from hiraku.resources.workflows.research.workflow import _children

    project = Project.discover()
    project.vault.create("task", type="task")
    project.vault.create("a", type="experiment", parent_id="task", sequence="1a")
    project.vault.create("b", type="experiment", parent_id="task", sequence=1)
    assert [item.id for item in _children(project)["task"]] == ["a", "b"]


def test_out_of_scope_finding_waits_for_the_researcher_alone(
    runner: CliRunner,
) -> None:
    project, session, _ = _autonomous_study()
    _design(project, session, "a", "b")
    implementing = _design_review(
        project,
        session,
        _verdict("a", "fix", _finding("The metric is wrong.", affects="task")),
        _verdict("b"),
    )
    # `b` is not held back by `a`'s open question.
    assert _step(implementing) == "implement"
    assert _value(implementing)["data"]["experiment"]["record_id"] == "b"
    sha = _commit("b")
    asked = resume_workflow(
        session,
        {"commit": sha, "smoke_command": "x", "smoke_output": "y"},
        project=project,
    )
    assert _step(asked) == "review_code"
    resume_workflow(session, {"decision": "approve"}, project=project)
    _analyze(project, session, sha, record="b")
    _result_review(project, session, evidence=[{**LOSS, "run_id": "run-b"}])
    ask = resume_workflow(
        session, {"decision": "stop", "reason": "Done"}, project=project
    )
    assert _step(ask) == "researcher"
    assert "wait for their answer" in _value(ask)["instruction"]
    assert _value(ask)["data"]["experiment"]["record_id"] == "a"

    review = resume_workflow(
        session, {"answer": "resolved", "note": "Metric fixed"}, project=project
    )
    assert _step(review) == "review_design"
    assert [item["id"] for item in _value(review)["data"]["experiments"]] == ["a"]


@pytest.mark.parametrize(
    ("answer", "after"), [("accept_risk", "implement"), ("conclude", "summarize")]
)
def test_researcher_answers_accept_the_risk_or_conclude(
    runner: CliRunner, answer: str, after: str
) -> None:
    project, session, _ = _autonomous_study()
    _design(project, session)
    asked = _design_review(
        project,
        session,
        _verdict("baseline", "fix", _finding("Wrong metric.", affects="setup")),
    )
    assert _step(asked) == "researcher"
    response = resume_workflow(session, {"answer": answer}, project=project)
    assert _step(response) == after
    experiment = project.vault.load("baseline")
    if answer == "accept_risk":
        assert experiment.approved_by == {"design": "researcher"}
        assert experiment.limitations[0]["source"] == "researcher"
    else:
        assert experiment.triage == "stop"
        assert experiment.review_failed["stage"] == "design"


def test_one_agent_cannot_act_in_two_roles(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    resume_workflow(
        session,
        {"experiments": [_plan()], "agent": "session-1"},
        project=project,
    )
    clash = resume_workflow(
        session,
        {"verdicts": [_verdict("baseline")], "sources": SOURCES, "agent": "session-1"},
        project=project,
    )
    assert _step(clash) == "review_design"
    assert "already acted as author" in _value(clash)["error"]
    implementing = resume_workflow(
        session,
        {"verdicts": [_verdict("baseline")], "sources": SOURCES, "agent": "session-2"},
        project=project,
    )
    assert _step(implementing) == "implement"


def test_acceptance_review_reopens_an_experiment_once(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    _to_result_review(project, session)
    _result_review(project, session)
    resume_workflow(session, {"decision": "stop", "reason": "Done"}, project=project)
    resume_workflow(session, {"report": "baseline wins"}, project=project)
    reopen = {
        "outcome": "reopen",
        "sources": SOURCES,
        "evidence": [LOSS],
        "reopen": [
            {
                "record_id": "baseline",
                "findings": [_finding("One seed.", affects="runs")],
            }
        ],
    }
    fixing = resume_workflow(session, reopen, project=project)
    assert _step(fixing) == "fix"
    assert _value(fixing)["data"]["kind"] == "acceptance"
    assert project.vault.load("task").report is None

    reviewing = _answer(
        project,
        session,
        "acceptance-1.1",
        "done",
        verdict="inconclusive",
        conclusion="One seed only",
    )
    assert _step(reviewing) == "review_result"
    _result_review(project, session, own_verdict="inconclusive")
    resume_workflow(session, {"report": "baseline: one seed"}, project=project)
    # The reopen budget is spent: the outcome records what stays open.
    done = resume_workflow(session, reopen, project=project)
    assert done["status"] == "completed"
    acceptance = project.vault.load("task").acceptance
    assert acceptance["outcome"] == "not_accepted"
    assert acceptance["caveats"] == ["baseline: One seed."]


def test_code_review_must_not_change_the_commit(runner: CliRunner) -> None:
    project, session, _ = _autonomous_study()
    code, _ = _to_code_review(project, session)
    assert _step(code) == "review_code"
    experiment = project.vault.load("baseline")
    experiment.commit = _commit("changed during the review")
    project.vault.save(experiment, overwrite=True)

    rejected = _approve_code(project, session)
    assert _step(rejected) == "review_code"
    assert "must not change code" in _value(rejected)["feedback"]


def test_reviews_are_skipped_when_a_person_approves(runner: CliRunner) -> None:
    project = _project()
    started = _start(project, task="task")
    assert "wait for their approval" in _value(started)["instruction"]
    assert _value(started)["step"] == "design"
    implementing = _design(project, started["workflow_session_id"])
    assert _value(implementing)["step"] == "implement"
    assert _value(implementing)["data"]["smoke_test_required"] is False


# Steps answered outside the harness


EXECUTOR = {"model": "reviewer-model", "base_url": "http://reviewer/v1"}


def _reviewer(monkeypatch, *replies: str) -> list[dict[str, Any]]:
    """Answer chat calls with `replies` in turn, repeating the last one."""
    from hiraku.workflows import executors

    calls: list[dict[str, Any]] = []

    def post(url, body, headers, timeout):
        calls.append(body)
        content = replies[min(len(calls), len(replies)) - 1]
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr(executors, "_post_json", post)
    return calls


APPROVED_RESULT = json.dumps(
    {
        "own_verdict": "supports",
        "decision": "approve",
        "findings": [],
        "sources": SOURCES,
        "evidence": [LOSS],
    }
)


def test_an_executor_answers_the_result_review_outside_the_harness(
    runner: CliRunner, monkeypatch
) -> None:
    calls = _reviewer(monkeypatch, APPROVED_RESULT)
    project, session, _ = _autonomous_study(executors={"review_result": EXECUTOR})
    response, sha = _to_code_review(project, session)
    _approve_code(project, session)
    # No interrupt for the result review: the executor answered it.
    assert _step(_analyze(project, session, sha)) == "triage"
    assert len(calls) == 1
    assert calls[0]["model"] == "reviewer-model"
    assert "run-1" in calls[0]["messages"][1]["content"]
    experiment = project.vault.load("baseline")
    assert experiment.result_review == "approved"
    review = [item for item in experiment.reviews if item["kind"] == "result"][-1]
    assert review["agent"].startswith("chat:reviewer-model#")
    logs = list((project.root / ".hiraku" / "executors").rglob("*-review_result.json"))
    assert len(logs) == 1


def test_a_failing_executor_hands_the_step_back_to_the_harness_once(
    runner: CliRunner, monkeypatch
) -> None:
    calls = _reviewer(monkeypatch, "not json")
    executor = {**EXECUTOR, "max_attempts": 2}
    project, session, _ = _autonomous_study(executors={"review_result": executor})
    response, sha = _to_code_review(project, session)
    _approve_code(project, session)
    handed_back = _analyze(project, session, sha)
    assert _step(handed_back) == "review_result"
    assert "handed back to you" in _value(handed_back)["error"]
    assert len(calls) == 2
    # Resuming re-runs the node; the executor is not called again.
    assert _step(_result_review(project, session)) == "triage"
    assert len(calls) == 2


def test_a_schema_error_is_sent_back_to_the_executor(
    runner: CliRunner, monkeypatch
) -> None:
    calls = _reviewer(monkeypatch, '{"decision": "approve"}', APPROVED_RESULT)
    project, session, _ = _autonomous_study(executors={"review_result": EXECUTOR})
    response, sha = _to_code_review(project, session)
    _approve_code(project, session)
    assert _step(_analyze(project, session, sha)) == "triage"
    assert len(calls) == 2
    assert "does not match the schema" in calls[1]["messages"][1]["content"]


def test_a_code_review_executor_receives_the_diff(
    runner: CliRunner, monkeypatch
) -> None:
    calls = _reviewer(monkeypatch, '{"decision": "approve", "findings": []}')
    project, session, _ = _autonomous_study(executors={"review_code": EXECUTOR})
    _approve_design(project, session)
    _commit("initial")
    Path("train.py").write_text("print('loss 0.5')\n")
    subprocess.run(["git", "add", "train.py"], check=True)
    response, sha = _implement(project, session, "baseline")
    assert _step(response) == "launch"
    assert "print('loss 0.5')" in calls[0]["messages"][1]["content"]
    assert project.vault.load("baseline").code_review == sha


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"executors": {"implement": EXECUTOR}}, "cannot run outside the harness"),
        ({"executors": {"triage": EXECUTOR}}, "needs a person's approval"),
    ],
)
def test_executors_are_limited_to_steps_without_tools_or_approval(
    runner: CliRunner, arguments: dict[str, Any], message: str
) -> None:
    project = _project()
    with pytest.raises(Exception, match=message):
        _start(project, task="task", **arguments)


# Jobs launched and awaited by Hiraku


def _job_command(project: Project, *, loss: str | None = "0.5") -> list[str]:
    """A command that records one run of the commit it runs at, or fails."""
    if loss is None:
        return [sys.executable, "-c", "raise SystemExit(3)"]
    runs = project.root / "runs.csv"
    script = (
        "import os, subprocess\n"
        "commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True)\n"
        f"with open({str(runs)!r}, 'a') as file:\n"
        "    record = os.environ['HIRAKU_RECORD_ID']\n"
        "    run = 'run-1' if record == 'baseline' else 'run-' + record\n"
        f"    file.write(f'{{run}},{{record}},{{commit.strip()}},{loss}\\n')\n"
    )
    return [sys.executable, "-c", script]


def _job_study(*, loss: str | None = "0.5") -> tuple[Project, str]:
    project = _project()
    _write_runs(project)
    started = _start(
        project,
        task="task",
        autonomous=True,
        reviews=["acceptance"],
        command=_job_command(project, loss=loss),
        jobs={"executor": "local-detached", "wait_timeout": 60.0},
    )
    session = started["workflow_session_id"]
    _design(project, session)
    return project, session


def test_hiraku_launches_and_waits_for_the_experiment_job(
    runner: CliRunner,
) -> None:
    project, session = _job_study()
    response, sha = _implement(project, session, "baseline")
    # Launch and wait ran without the harness; the job recorded its run.
    assert _step(response) == "analyze"
    assert _value(response)["data"]["runs"][0]["run_id"] == "run-1"
    [job] = Submission.list(project, record_id="baseline")
    assert job.status.state == "COMPLETED"
    worktrees = project.root / ".hiraku" / "worktrees"
    [worktree] = [path for path in worktrees.rglob("baseline-*") if path.is_dir()]
    assert worktree.name == f"baseline-{sha[:12]}"


def test_a_job_that_records_no_run_sends_the_experiment_back(
    runner: CliRunner,
) -> None:
    project, session = _job_study(loss=None)
    response, _ = _implement(project, session, "baseline")
    assert _step(response) == "implement"
    failure = _value(response)["data"]["failure"]
    assert "ended FAILED (exit code 3)" in failure
    assert project.vault.load("baseline").repairs == 1


def test_studio_entry_point_exports_the_research_graph(runner: CliRunner) -> None:
    from importlib.util import module_from_spec, spec_from_file_location

    path = Path("hiraku/workflows/research/studio.py").resolve()
    spec = spec_from_file_location("research_studio", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    assert "launch" in module.graph.get_graph().nodes


# Headless coding agents


FAKE_AGENT = Path(__file__).parent / "fixtures" / "fake_agent.py"


def _fake_agent(**fields: Any) -> dict[str, Any]:
    return {
        "kind": "cli",
        "agent": "custom",
        "command": [sys.executable, str(FAKE_AGENT)],
        **fields,
    }


def test_a_headless_agent_implements_in_the_experiments_own_worktree(
    runner: CliRunner,
) -> None:
    project = _project()
    _commit("initial")
    started = _start(
        project,
        task="task",
        autonomous=True,
        reviews=["acceptance"],
        executors={"implement": _fake_agent()},
    )
    response = _design(project, started["workflow_session_id"])
    assert _step(response) == "launch"
    experiment = project.vault.load("baseline")
    assert experiment.smoke_output == "loss 0.5"
    branches = subprocess.check_output(
        ["git", "branch", "--list", "hiraku/research/*/baseline"], text=True
    )
    assert branches.strip()
    tip = subprocess.check_output(
        ["git", "rev-parse", branches.split()[-1]], text=True
    ).strip()
    assert experiment.commit == tip
    # The person's checkout is untouched.
    assert not Path("train.py").exists()


def test_an_uncommitted_change_is_handed_back_to_the_harness(
    runner: CliRunner, monkeypatch
) -> None:
    monkeypatch.setenv("FAKE_AGENT_NO_COMMIT", "1")
    project = _project()
    _commit("initial")
    started = _start(
        project,
        task="task",
        autonomous=True,
        reviews=["acceptance"],
        executors={"implement": _fake_agent(max_attempts=1)},
    )
    response = _design(project, started["workflow_session_id"])
    assert _step(response) == "implement"
    assert "uncommitted changes" in _value(response)["error"]


def test_a_study_runs_out_of_harness_from_design_to_acceptance(
    runner: CliRunner, monkeypatch, tmp_path: Path
) -> None:
    log = tmp_path / "agent.log"
    monkeypatch.setenv("FAKE_AGENT_LOG", str(log))
    project = _project()
    _commit("initial")
    _write_runs(project)
    started = _start(
        project,
        task="task",
        autonomous=True,
        command=_job_command(project),
        out_of_harness=_fake_agent(),
        jobs={"executor": "local-detached", "wait_timeout": 60.0},
    )
    # No step needed the harness: the study ran to its end.
    assert not started.get("interrupts"), started["interrupts"][0]["value"].get("error")
    steps = [line.split("\t")[0] for line in log.read_text().splitlines()]
    assert steps == [
        "Design",
        "Review design",
        "Implement",
        "Analyze",
        "Review result",
        "Triage",
        "Summarize",
        "Acceptance review",
    ]
    design_dir = log.read_text().splitlines()[0].split("\t")[1]
    assert "/.hiraku/worktrees/" in design_dir
    experiment = project.vault.load("baseline")
    assert experiment.verdict == "supports"
    assert experiment.result_review == "approved"
    assert project.vault.load("task").acceptance["outcome"] == "accept"


def test_out_of_harness_needs_an_autonomous_study(runner: CliRunner) -> None:
    project = _project()
    with pytest.raises(Exception, match="needs `autonomous`"):
        _start(project, task="task", out_of_harness=_fake_agent())


def test_an_answer_the_node_keeps_rejecting_is_handed_back(
    runner: CliRunner, monkeypatch
) -> None:
    wrong = json.loads(APPROVED_RESULT)
    wrong["evidence"] = [{**LOSS, "value": 0.1}]
    calls = _reviewer(monkeypatch, json.dumps(wrong))
    executor = {**EXECUTOR, "max_attempts": 2}
    project, session, _ = _autonomous_study(executors={"review_result": executor})
    response, sha = _to_code_review(project, session)
    _approve_code(project, session)
    handed_back = _analyze(project, session, sha)
    assert _step(handed_back) == "review_result"
    assert "without meeting the workflow's checks" in _value(handed_back)["error"]
    assert len(calls) <= 3


def test_an_experiment_session_works_on_its_experiment_only(
    runner: CliRunner,
) -> None:
    project, study, _ = _autonomous_study(reviews=["acceptance"])
    designed = _design(project, study, "baseline", "second")
    assert _step(designed) == "implement"
    assert _value(designed)["data"]["experiment"]["record_id"] == "baseline"

    started = _start(
        project,
        task="task",
        autonomous=True,
        reviews=["acceptance"],
        experiment="second",
    )
    assert _step(started) == "implement"
    assert _value(started)["data"]["experiment"]["record_id"] == "second"
    sha = _commit("second")
    analyzing = resume_workflow(
        started["workflow_session_id"],
        {"commit": sha, "smoke_command": "true", "smoke_output": "ok"},
        project=project,
    )
    # It launches its own experiment; the other one is not its to launch.
    assert _step(analyzing) == "launch"
    assert _value(analyzing)["data"]["experiment"]["record_id"] == "second"
    # Launched, it waits for its own experiment only, not the study's others.
    baseline = project.vault.load("baseline")
    baseline.commit, baseline.state = sha, "launched"
    project.vault.save(baseline, overwrite=True)
    waiting = resume_workflow(
        started["workflow_session_id"], {"event": "launched"}, project=project
    )
    assert _step(waiting) == "wait"
    assert [item["id"] for item in _value(waiting)["data"]["launched"]] == ["second"]


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"experiment": "baseline"}, "`experiment` needs `task`"),
        (
            {"task": "task", "experiment": "baseline", "parallel": 2},
            "cannot run `parallel`",
        ),
        ({"task": "task", "experiment": "task"}, "is not an experiment record"),
    ],
)
def test_experiment_and_parallel_options_are_checked(
    runner: CliRunner, arguments: dict[str, Any], message: str
) -> None:
    project = _project()
    with pytest.raises(Exception, match=message):
        _start(project, **arguments)


def _until(predicate, timeout: float = 180.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.5)
    raise AssertionError("Timed out")


def test_a_parallel_study_runs_each_experiment_in_its_own_session(
    runner: CliRunner, monkeypatch, tmp_path: Path
) -> None:
    log = tmp_path / "agent.log"
    monkeypatch.setenv("FAKE_AGENT_LOG", str(log))
    monkeypatch.setenv("FAKE_AGENT_DESIGNS", "2")
    project = _project()
    _commit("initial")
    _write_runs(project)
    started = start_workflow(
        "research",
        {
            "command": _job_command(project),
            "task": "task",
            "autonomous": True,
            "out_of_harness": _fake_agent(),
            "jobs": {"executor": "local-detached", "wait_timeout": 60.0},
            "parallel": 2,
            "poll": 0.2,
        },
        project=project,
        detach=True,
    )
    study = started["workflow_session_id"]

    def finished() -> dict[str, Any] | None:
        status = workflow_status(study, project=project)
        assert status["status"] != "failed", status.get("error")
        return status if status["status"] in ("completed", "waiting") else None

    status = _until(finished)
    assert status["status"] == "completed", status["interrupts"]
    children = sessions.sessions(project, parent=study)
    assert sorted(entry["label"] for entry in children) == ["baseline", "variant-2"]
    assert {entry["status"] for entry in children} == {"completed"}
    for record_id in ("baseline", "variant-2"):
        assert project.vault.load(record_id).verdict == "supports"
    assert project.vault.load("task").acceptance["outcome"] == "accept"
    # The study designed and summarized; each experiment session did the rest.
    steps = [line.split("\t")[0] for line in log.read_text().splitlines()]
    assert steps.count("Design") == 1
    assert steps.count("Implement") == 2
    assert steps[-2:] == ["Summarize", "Acceptance review"]
    started_events = [
        event
        for event in sessions.events(project, study)
        if event["type"] == "experiment.started"
    ]
    assert len(started_events) == 2
    # The sessions tell what happened to the research, not only which step ran.
    logged = {event["type"] for event in sessions.events(project)}
    assert {
        "experiment.designed",
        "experiment.implemented",
        "job.submitted",
        "job.finished",
        "experiment.analyzed",
        "review",
        "triage",
        "study.summarized",
        "acceptance",
    } <= logged
    [analyzed, *_] = [
        event
        for event in sessions.events(project)
        if event["type"] == "experiment.analyzed"
    ]
    assert analyzed["verdict"] == "supports"
    branches = subprocess.check_output(
        ["git", "branch", "--list", "hiraku/research/*"], text=True
    ).split()
    key = study.partition(":")[2][:8]
    assert f"hiraku/research/{key}/baseline" in branches
    assert f"hiraku/research/{key}/variant-2" in branches


def test_guidance_goes_to_the_next_step_an_agent_answers(
    runner: CliRunner, monkeypatch, tmp_path: Path
) -> None:
    log = tmp_path / "agent.log"
    monkeypatch.setenv("FAKE_AGENT_LOG", str(log))
    project = _project()
    _commit("initial")
    started = _start(
        project,
        task="task",
        autonomous=True,
        reviews=["acceptance"],
        executors={"implement": _fake_agent()},
    )
    study = started["workflow_session_id"]
    assert _step(started) == "design"
    note = sessions.add_guidance(project, study, "Try a cosine schedule.")
    # The harness answers the design; the agent that implements gets the note.
    launching = _design(project, study)
    assert _step(launching) == "launch"
    assert "guidance" not in _value(launching)
    [taken] = sessions.control(project, study)["guidance"]
    assert taken["step"] == "implement"
    applied = [
        (event["step"], event["note"])
        for event in sessions.events(project, study)
        if event["type"] == "guidance.applied"
    ]
    assert applied == [("implement", note["id"])]
    assert log.read_text().splitlines()[0].endswith("\tguided")


def test_a_hypothesis_joins_the_study_as_a_designed_experiment(
    runner: CliRunner,
) -> None:
    project, study, _ = _autonomous_study(reviews=["design", "acceptance"])
    _design(project, study)
    added = add_hypothesis(
        study,
        {
            **_plan("person-idea"),
            "hypothesis": "Warmup matters",
        },
        project=project,
    )
    assert added["experiment"] == "person-idea"
    record = project.vault.load("person-idea")
    assert record.parent_id == "task"
    assert record.state == "designed"
    assert record.review_stages == ["design", "acceptance"]
    assert record.sequence == 2
    with pytest.raises(Exception, match="not an experiment"):
        add_hypothesis(
            study, {**_plan("other"), "parent": "project-setup"}, project=project
        )
    events = [event["type"] for event in sessions.events(project, study)]
    assert "hypothesis.added" in events
    assert sessions.control(project, study)["nudge"] == 1
