"""Run project-authored LangGraph workflows through a small MCP interface."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import os
import re
import socket
import sqlite3
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import frontmatter
from filelock import FileLock
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field

from ..errors import HirakuError, ValidationError, WorkflowError
from ..project import Project
from . import sessions

_WORKFLOW_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*$")
_CHECKPOINTS = "langgraph-checkpoints.sqlite"


class WorkflowStart(BaseModel):
    """Common request envelope for starting a project-defined workflow."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(description="Project workflow ID.")
    arguments: dict[str, Any] = Field(
        default_factory=dict,
        description="Workflow-specific inputs; see that workflow's input schema.",
    )
    detach: bool = Field(
        default=False,
        description="Advance the session in a background runner and return at "
        "once; follow it with workflow_status.",
    )


class WorkflowResume(BaseModel):
    """Common request envelope for resuming an interrupted workflow."""

    model_config = ConfigDict(extra="forbid")

    workflow_session_id: str = Field(
        description="Workflow session ID returned by workflow_start."
    )
    response: dict[str, Any] = Field(
        description="Response to the current graph interrupt."
    )
    checkpoint_id: str = Field(description="Checkpoint ID from workflow status.")
    detach: bool = Field(
        default=False,
        description="Go on in a background runner and return at once.",
    )


def checkpoint_database(project: Project, session_id: str | None = None) -> Path:
    """Return a session's checkpoint database.

    Every session has its own database under ``.hiraku/checkpoints/``. Sessions
    started before that live in the shared ``.hiraku/langgraph-checkpoints.sqlite``,
    which is also what this returns without a session.
    """
    legacy = project.root / ".hiraku" / _CHECKPOINTS
    if session_id is None:
        return legacy
    own = sessions.checkpoint_path(project, session_id)
    if not own.exists() and legacy.is_file() and _has_thread(legacy, session_id):
        return legacy
    return own


def _has_thread(database: Path, session_id: str) -> bool:
    try:
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
            row = connection.execute(
                "SELECT 1 FROM checkpoints WHERE thread_id = ? LIMIT 1", (session_id,)
            ).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


def _prepare_checkpoint_storage(project: Project) -> None:
    """Ensure the project-root checkpoint directory exists."""
    (project.root / ".hiraku").mkdir(parents=True, exist_ok=True)


def workflow_ids(*, project: Project) -> list[str]:
    """List project workflow folders that define a LangGraph workflow.py."""
    if not project.workflows_dir.is_dir():
        return []
    return sorted(
        path.name
        for path in project.workflows_dir.iterdir()
        if path.is_dir()
        and not path.name.startswith((".", "_"))
        and _WORKFLOW_ID.fullmatch(path.name)
        and (path / "workflow.py").is_file()
    )


def workflow_details(*, project: Project) -> list[dict[str, Any]]:
    """Return lightweight listing data for LangGraph workflows."""
    details = []
    for workflow_id in workflow_ids(project=project):
        path = project.workflows_dir / workflow_id / "workflow.md"
        fields = frontmatter.load(path).metadata
        detail: dict[str, Any] = {
            "id": workflow_id,
            "description": fields.get("description"),
        }
        capabilities = fields.get("required_capabilities")
        if isinstance(capabilities, list) and all(
            isinstance(item, str) for item in capabilities
        ):
            detail["required_capabilities"] = capabilities
        module = _import_graph(project.workflows_dir / workflow_id / "workflow.py")
        detail["input_schema"] = _workflow_input_schema(module, workflow_id)
        details.append(detail)
    return details


def start_workflow(
    workflow_id: str,
    arguments: Mapping[str, Any] | None = None,
    *,
    project: Project,
    detach: bool = False,
    parent: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """Start a LangGraph workflow session.

    By default the call runs the graph until it completes or interrupts. With
    `detach`, a background runner advances it and the call returns at once; a
    `parent` session and a `label` (such as an experiment ID) group sessions.
    """
    available = workflow_ids(project=project)
    if workflow_id not in available:
        raise WorkflowError(
            f"Unknown LangGraph workflow {workflow_id!r}; available: "
            f"{', '.join(available) or 'none'}"
        )
    workflow_session_id = f"{workflow_id}:{uuid4().hex}"
    sessions.register(
        project,
        workflow_session_id,
        workflow_id,
        dict(arguments or {}),
        parent=parent,
        label=label,
    )
    if detach:
        sessions.spawn(project, workflow_session_id)
        return _detached(workflow_id, workflow_session_id)
    return run_session(workflow_session_id, project=project)


def resume_workflow(
    workflow_session_id: str,
    response: Mapping[str, Any],
    *,
    project: Project,
    checkpoint_id: str,
    detach: bool = False,
) -> dict[str, Any]:
    """Resume a paused graph with a structured response.

    With `detach`, the response is checked against the session's current
    interrupt and a background runner goes on from there.
    """
    if detach:
        status = workflow_status(workflow_session_id, project=project)
        if status["status"] != "waiting":
            raise ValidationError(
                f"Workflow session {workflow_session_id!r} is not waiting for input"
            )
        if checkpoint_id != status["checkpoint_id"]:
            raise ValidationError("Workflow checkpoint has changed; inspect its status")
        sessions.spawn(
            project,
            workflow_session_id,
            response=dict(response),
            checkpoint_id=checkpoint_id,
        )
        return _detached(status["workflow_id"], workflow_session_id)
    return run_session(
        workflow_session_id,
        project=project,
        response=response,
        checkpoint_id=checkpoint_id,
    )


def _detached(workflow_id: str, workflow_session_id: str) -> dict[str, Any]:
    return {
        "workflow_session_id": workflow_session_id,
        "workflow_id": workflow_id,
        "status": "running",
        "interrupts": [],
    }


def run_session(
    workflow_session_id: str,
    *,
    project: Project,
    response: Mapping[str, Any] | None = None,
    checkpoint_id: str | None = None,
) -> dict[str, Any]:
    """Advance a session until it completes or interrupts; the runner's work.

    A new session starts from the arguments it was registered with. A waiting
    session needs a `response` to its interrupt and the `checkpoint_id` it
    answers; a session that stopped between steps goes on from its last
    checkpoint. Only one runner advances a session at a time.
    """
    lock_dir = project.root / ".hiraku" / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_name = hashlib.sha256(workflow_session_id.encode()).hexdigest()
    with FileLock(str(lock_dir / f"{lock_name}.lock")):
        try:
            return _run_locked(workflow_session_id, project, response, checkpoint_id)
        except ValidationError:
            # A rejected response leaves the session waiting, even when a
            # detached runner was already marked as running for it.
            entry = sessions.load(project, workflow_session_id)
            if response is not None and entry and entry.get("status") == "running":
                sessions.update(project, workflow_session_id, status="waiting")
            raise


def _run_locked(
    workflow_session_id: str,
    project: Project,
    response: Mapping[str, Any] | None,
    checkpoint_id: str | None,
) -> dict[str, Any]:
    graph_workflow = _session_workflow_id(workflow_session_id, project)
    entry = sessions.load(project, workflow_session_id)
    with _compiled_graph(graph_workflow, project, workflow_session_id) as graph:
        snapshot = graph.get_state(_thread_config(workflow_session_id))
        invocation: Any
        if response is not None:
            if not snapshot.values:
                raise ValidationError(
                    f"LangGraph workflow session {workflow_session_id!r} was not found"
                )
            if not snapshot.next:
                raise ValidationError(
                    f"Workflow session {workflow_session_id!r} is not waiting for input"
                )
            current_id = snapshot.config.get("configurable", {}).get("checkpoint_id")
            if not checkpoint_id or checkpoint_id != current_id:
                raise ValidationError(
                    "Workflow checkpoint has changed; inspect its status"
                )
            invocation = Command(resume=dict(response))
        elif not snapshot.values:
            if entry is None or "arguments" not in entry:
                raise ValidationError(
                    f"LangGraph workflow session {workflow_session_id!r} was not found"
                )
            invocation = {
                "arguments": entry["arguments"],
                "run_id": workflow_session_id,
            }
        elif snapshot.next and not any(task.interrupts for task in snapshot.tasks):
            # The last runner stopped between steps: go on from there.
            invocation = None
        else:
            result = _snapshot_result(graph_workflow, workflow_session_id, snapshot)
            _record_status(project, result)
            return result
        sessions.request_pause(project, workflow_session_id, False)
        sessions.update(
            project,
            workflow_session_id,
            status="running",
            pid=os.getpid(),
            host=socket.gethostname(),
            error=None,
            waiting_for=[],
        )
        sessions.append_event(
            project,
            workflow_session_id,
            "session.resumed" if snapshot.values else "session.started",
            pid=os.getpid(),
        )
        try:
            result = _invoke_workflow(
                graph, graph_workflow, workflow_session_id, invocation, project
            )
        except BaseException as exc:
            message = f"{type(exc).__name__}: {exc}"
            sessions.update(
                project, workflow_session_id, status="failed", error=message
            )
            sessions.append_event(
                project, workflow_session_id, "session.failed", error=message
            )
            raise
        _record_status(project, result)
        return result


def _record_status(project: Project, result: Mapping[str, Any]) -> None:
    session_id = result["workflow_session_id"]
    waiting_for = [
        item["value"].get("step")
        for item in result["interrupts"]
        if isinstance(item.get("value"), dict)
    ]
    previous = (sessions.load(project, session_id) or {}).get("status")
    sessions.update(
        project,
        session_id,
        status=result["status"],
        waiting_for=waiting_for,
        checkpoint_id=result.get("checkpoint_id"),
    )
    if previous != result["status"]:
        sessions.append_event(
            project,
            session_id,
            f"session.{result['status']}",
            waiting_for=waiting_for or None,
        )


def workflow_status(workflow_session_id: str, *, project: Project) -> dict[str, Any]:
    """Inspect a checkpointed graph run without advancing it.

    A session whose runner is advancing it, or has failed, reports `running` or
    `failed` (with `error`) instead of its last checkpoint's status.
    """
    graph_workflow = _session_workflow_id(workflow_session_id, project)
    entry = sessions.load(project, workflow_session_id)
    with _compiled_graph(graph_workflow, project, workflow_session_id) as graph:
        snapshot = graph.get_state(_thread_config(workflow_session_id))
        if not snapshot.values:
            if entry is None:
                raise ValidationError(
                    f"LangGraph workflow session {workflow_session_id!r} was not found"
                )
            # Registered, but its runner has not saved a checkpoint yet.
            result = {
                **_detached(graph_workflow, workflow_session_id),
                "checkpoint_id": None,
            }
        else:
            result = _snapshot_result(graph_workflow, workflow_session_id, snapshot)
    if entry and entry.get("status") in (
        "queued",
        "running",
        "paused",
        "failed",
        "stopped",
    ):
        result["status"] = entry["status"]
        if entry.get("error"):
            result["error"] = entry["error"]
    return result


def workflow_mermaid(workflow_id: str, *, project: Project) -> str:
    """Render a workflow's compiled LangGraph topology as Mermaid text."""
    with _compiled_graph(workflow_id, project, None) as graph:
        return graph.get_graph().draw_mermaid()


def _session_workflow_id(workflow_session_id: str, project: Project) -> str:
    """Resolve the workflow encoded in a current-format session ID."""
    workflow_id, separator, checkpoint_id = workflow_session_id.partition(":")
    if (
        not separator
        or not _WORKFLOW_ID.fullmatch(workflow_id)
        or not re.fullmatch(r"[0-9a-f]{32}", checkpoint_id)
        or workflow_id not in workflow_ids(project=project)
    ):
        raise ValidationError(
            f"LangGraph workflow session {workflow_session_id!r} was not found"
        )
    return workflow_id


@contextmanager
def _compiled_graph(
    workflow_id: str, project: Project, workflow_session_id: str | None
) -> Iterator[Any]:
    available_workflows = workflow_ids(project=project)
    if workflow_id not in available_workflows:
        available = ", ".join(available_workflows) or "none"
        raise WorkflowError(
            f"Unknown LangGraph workflow {workflow_id!r}; available: {available}"
        )
    directory = project.workflows_dir / workflow_id
    module = _import_graph(directory / "workflow.py")
    _workflow_input_schema(module, workflow_id)
    factory = getattr(module, "build_graph", None)
    if not callable(factory):
        raise WorkflowError(f"{directory / 'workflow.py'} must export build_graph")
    with _checkpointer(project, workflow_session_id) as checkpointer:
        try:
            graph = factory(checkpointer, project=project)
        except Exception as exc:
            raise WorkflowError(
                f"Cannot build LangGraph workflow {workflow_id!r}: {exc}"
            ) from exc
        if not callable(getattr(graph, "invoke", None)) or not callable(
            getattr(graph, "get_state", None)
        ):
            raise WorkflowError(
                f"{directory / 'workflow.py'} build_graph must return a compiled graph"
            )
        yield graph


@contextmanager
def _checkpointer(project: Project, workflow_session_id: str | None) -> Iterator[Any]:
    """The session's own SQLite checkpointer; in memory to only draw a graph."""
    if workflow_session_id is None:
        yield InMemorySaver()
        return
    _prepare_checkpoint_storage(project)
    database = checkpoint_database(project, workflow_session_id)
    with SqliteSaver.from_conn_string(str(database)) as checkpointer:
        yield checkpointer


def _workflow_input_schema(module: ModuleType, workflow_id: str) -> dict[str, Any]:
    factory = getattr(module, "input_schema", None)
    if not callable(factory):
        raise WorkflowError(
            f"Workflow {workflow_id!r} must export input_schema() to declare its "
            "start-input JSON Schema"
        )
    try:
        schema = factory()
    except Exception as exc:
        raise WorkflowError(
            f"Cannot load input schema for workflow {workflow_id!r}: {exc}"
        ) from exc
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise WorkflowError(
            f"Workflow {workflow_id!r} input_schema() must return a JSON Schema "
            "object with type 'object'"
        )
    return schema


def _import_graph(path: Path) -> ModuleType:
    # Reload on each operation so edits to project workflow files take effect.
    digest = hashlib.sha256(str(path.parent.parent.resolve()).encode()).hexdigest()
    name = f"_hiraku_langgraph_{digest[:16]}_{path.parent.name}"
    sys.modules.pop(name, None)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise WorkflowError(f"Cannot import LangGraph workflow {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(name, None)
        raise WorkflowError(
            f"Cannot import LangGraph workflow {path}: {type(exc).__name__}: {exc}"
        ) from exc
    return module


def _thread_config(workflow_session_id: str) -> dict[str, dict[str, str]]:
    return {"configurable": {"thread_id": workflow_session_id}}


def _invoke_workflow(
    graph: Any,
    workflow_id: str,
    workflow_session_id: str,
    invocation: Any,
    project: Project,
) -> dict[str, Any]:
    config = _thread_config(workflow_session_id)
    paused = False
    # Each step's checkpoint is saved before the next starts, so a pause between
    # steps loses nothing.
    for chunk in graph.stream(
        invocation, config, stream_mode="updates", durability="sync"
    ):
        for node, update in chunk.items():
            if node.startswith("__"):
                continue
            following = update.get("step") if isinstance(update, dict) else None
            sessions.append_event(
                project,
                workflow_session_id,
                "step.finished",
                node=node,
                next=following if isinstance(following, str) else None,
            )
        if sessions.pause_requested(project, workflow_session_id):
            paused = True
            break
    snapshot = graph.get_state(config)
    result = _snapshot_result(workflow_id, workflow_session_id, snapshot)
    if paused and snapshot.next and not result["interrupts"]:
        result["status"] = "paused"
    return result


def _snapshot_result(
    workflow_id: str, workflow_session_id: str, snapshot: Any
) -> dict[str, Any]:
    interrupts = [
        {"id": item.id, "value": item.value}
        for task in snapshot.tasks
        for item in task.interrupts
    ]
    completed = not snapshot.next and not interrupts
    result = {
        "workflow_session_id": workflow_session_id,
        "workflow_id": workflow_id,
        "status": "completed" if completed else "waiting",
        "interrupts": interrupts,
        "checkpoint_id": snapshot.config.get("configurable", {}).get("checkpoint_id"),
    }
    if completed:
        result["result"] = snapshot.values.get("final")
    return result


def stop_session(
    workflow_session_id: str, *, project: Project, by: str = "person"
) -> dict[str, Any]:
    """Stop a session, the sessions it started, and the jobs they submitted.

    A running runner and its agents get SIGTERM; jobs that the session logged as
    submitted and that are not final are cancelled. The session's checkpoint is
    kept, so `run_session` can take it up again.
    """
    import signal

    from ..job import Submission

    entry = sessions.load(project, workflow_session_id)
    if entry is None:
        raise ValidationError(f"Workflow session {workflow_session_id!r} was not found")
    stopped = []
    for child in sessions.sessions(project, parent=workflow_session_id):
        if child.get("status") not in sessions.FINAL:
            stopped += stop_session(
                child["workflow_session_id"], project=project, by=by
            )["stopped"]
    if entry.get("status") == "running" and entry.get("host") not in (
        None,
        socket.gethostname(),
    ):
        raise ValidationError(
            f"Session {workflow_session_id!r} runs on {entry['host']}; stop it there"
        )
    was = entry.get("status")
    sessions.update(
        project, workflow_session_id, status="stopped", error=f"Stopped by {by}"
    )
    if was == "running" and isinstance(entry.get("pid"), int):
        # The runner leads its own process group, with its agents.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(entry["pid"], signal.SIGTERM)
    cancelled, errors = [], []
    for event in sessions.events(project, workflow_session_id):
        if event.get("type") != "job.submitted" or not event.get("job"):
            continue
        try:
            submission = Submission.load(project, str(event["job"]))
            if not submission.status.final:
                submission.cancel(project)
                cancelled.append(submission.id)
        except HirakuError as exc:
            errors.append(str(exc))
    sessions.append_event(
        project,
        workflow_session_id,
        "session.stopped",
        by=by,
        cancelled=cancelled or None,
        errors=errors or None,
    )
    return {
        "workflow_session_id": workflow_session_id,
        "status": "stopped",
        "stopped": [workflow_session_id, *stopped],
        "cancelled_jobs": cancelled,
        "errors": errors,
    }


def pause_session(workflow_session_id: str, *, project: Project) -> dict[str, Any]:
    """Ask a running session to pause after its current step."""
    status = workflow_status(workflow_session_id, project=project)
    if status["status"] != "running":
        raise ValidationError(
            f"Session {workflow_session_id!r} is {status['status']}, not running"
        )
    sessions.request_pause(project, workflow_session_id)
    sessions.nudge(project, workflow_session_id)
    sessions.append_event(project, workflow_session_id, "session.pause_requested")
    return {**status, "pause_requested": True}


def continue_session(workflow_session_id: str, *, project: Project) -> dict[str, Any]:
    """Hand a paused, stopped, failed or queued session to a new runner."""
    status = workflow_status(workflow_session_id, project=project)
    if status["status"] not in ("paused", "stopped", "failed", "queued"):
        raise ValidationError(
            f"Session {workflow_session_id!r} is {status['status']}; only a paused, "
            "stopped, failed or queued session can go on"
        )
    sessions.spawn(project, workflow_session_id)
    sessions.append_event(project, workflow_session_id, "session.continued")
    return _detached(status["workflow_id"], workflow_session_id)


def add_hypothesis(
    workflow_session_id: str, plan: Mapping[str, Any], *, project: Project
) -> dict[str, Any]:
    """Add a hypothesis to a study, through its workflow's `add_hypothesis`.

    The study picks it up the next time it looks at its experiments.
    """
    workflow_id = _session_workflow_id(workflow_session_id, project)
    entry = sessions.load(project, workflow_session_id)
    if entry is None or "arguments" not in entry:
        raise ValidationError(
            f"Workflow session {workflow_session_id!r} has no recorded arguments"
        )
    module = _import_graph(project.workflows_dir / workflow_id / "workflow.py")
    hook = getattr(module, "add_hypothesis", None)
    if not callable(hook):
        raise ValidationError(f"Workflow {workflow_id!r} does not take hypotheses")
    record_id = hook(project=project, arguments=entry["arguments"], plan=dict(plan))
    sessions.append_event(
        project, workflow_session_id, "hypothesis.added", experiment=record_id
    )
    sessions.nudge(project, workflow_session_id)
    return {"workflow_session_id": workflow_session_id, "experiment": record_id}
