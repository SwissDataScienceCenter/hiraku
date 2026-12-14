"""Persist native LangGraph execution events for passive Studio monitoring."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from langgraph.config import get_config, get_stream_writer
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from ..persistence.database import (
    AgentSession,
    ProjectEvent,
    WorkflowExecution,
    WorkflowTask,
)

_TERMINAL = {"completed", "failed", "interrupted"}


def associate_current_task(*, session_id: str, turn_id: str) -> None:
    """Associate the calling LangGraph task with an existing ACP session turn.

    Call this from inside a node before invoking ``AgentSessions.ask``. The
    task ID and namespace come from LangGraph's own runtime configuration.
    """
    config = get_config()
    configurable = config.get("configurable", {})
    writer = get_stream_writer()
    writer(
        {
            "type": "session_association",
            "task_id": configurable.get("__pregel_task_id"),
            "session_id": session_id,
            "turn_id": turn_id,
        }
    )


class Workflows:
    """Application interface for registering and streaming compiled graphs."""

    def __init__(self, sessions: sessionmaker, *, heartbeat_interval: float = 10):
        self.sessions = sessions
        self.heartbeat_interval = heartbeat_interval

    async def stream(
        self,
        *,
        project_id: str,
        name: str,
        graph: Any,
        inputs: Any,
        workflow_id: str | None = None,
        objective: str = "",
        config: Mapping[str, Any] | None = None,
        definition_snapshot: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Run ``graph`` natively while recording task, update and custom events."""
        workflow_id = workflow_id or str(uuid4())
        started_at = datetime.now(UTC)
        graph_snapshot = _topology(graph)
        initial_event = self._record_workflow(
            workflow_id,
            project_id,
            "workflow.started",
            {
                "workflow_id": workflow_id,
                "name": name,
                "objective": objective,
                "status": "running",
            },
            create={
                "name": name,
                "objective": objective,
                "graph": graph_snapshot,
                "definition_snapshot": (
                    _json_value(definition_snapshot)
                    if definition_snapshot is not None
                    else None
                ),
                "inputs": _json_value(inputs),
                "process_id": os.getpid(),
                "host_id": socket.gethostname(),
                "started_at": started_at,
            },
        )
        yield initial_event

        iterator = graph.astream(
            inputs,
            config=dict(config or {}),
            stream_mode=["tasks", "updates", "custom", "values"],
            subgraphs=True,
        ).__aiter__()
        next_event = asyncio.create_task(anext(iterator))
        interrupted = False
        final_values: Any = None
        try:
            while True:
                done, _pending = await asyncio.wait(
                    {next_event}, timeout=self.heartbeat_interval
                )
                if not done:
                    self._heartbeat(workflow_id)
                    continue
                try:
                    item = next_event.result()
                except StopAsyncIteration:
                    break
                next_event = asyncio.create_task(anext(iterator))
                namespace, mode, data = item
                namespace = tuple(namespace)
                if mode == "tasks":
                    event = self._task_event(
                        workflow_id,
                        project_id,
                        namespace,
                        data,
                    )
                    if data.get("interrupts"):
                        interrupted = True
                    yield event
                elif mode == "updates":
                    yield self._publish(
                        workflow_id,
                        project_id,
                        "workflow.update",
                        {
                            "workflow_id": workflow_id,
                            "namespace": list(namespace),
                            "updates": _json_value(data),
                        },
                    )
                elif mode == "custom" and isinstance(data, Mapping):
                    if data.get("type") == "session_association":
                        event = self._association_event(
                            workflow_id, project_id, namespace, data
                        )
                        if event is not None:
                            yield event
                elif mode == "values":
                    final_values = _json_value(data)

            if getattr(graph, "checkpointer", None) is not None:
                snapshot = await graph.aget_state(dict(config or {}))
                final_values = _json_value(snapshot.values)
                interrupted = interrupted or bool(snapshot.next)
            status = "interrupted" if interrupted else "completed"
            yield self._finish(workflow_id, project_id, status, outputs=final_values)
        except asyncio.CancelledError:
            self._finish(
                workflow_id,
                project_id,
                "interrupted",
                error="The workflow stream was cancelled by its host process.",
            )
            raise
        except GeneratorExit:
            self._finish(
                workflow_id,
                project_id,
                "interrupted",
                error="The workflow event consumer closed its stream.",
            )
            raise
        except BaseException as exc:
            self._finish(workflow_id, project_id, "failed", error=str(exc))
            raise
        finally:
            if not next_event.done():
                next_event.cancel()
            await asyncio.gather(next_event, return_exceptions=True)
            close = getattr(iterator, "aclose", None)
            if close is not None:
                await close()

    def _task_event(
        self,
        workflow_id: str,
        project_id: str,
        namespace: tuple[str, ...],
        data: Mapping[str, Any],
    ) -> dict[str, Any]:
        task_id = str(data.get("id", "unknown"))
        is_start = "input" in data and "result" not in data and "error" not in data
        error = data.get("error")
        interrupts = data.get("interrupts") or []
        status = (
            "running"
            if is_start
            else ("interrupted" if interrupts else "failed" if error else "completed")
        )
        payload = {
            "workflow_id": workflow_id,
            "task_id": task_id,
            "namespace": list(namespace),
            "node_name": str(data.get("name", "unknown")),
            "status": status,
            "input": _json_value(data.get("input")) if is_start else None,
            "output": _json_value(data.get("result")) if not is_start else None,
            "error": _error_text(error),
            "interrupts": _json_value(interrupts),
        }
        now = datetime.now(UTC)
        with self.sessions.begin() as db:
            workflow = db.get(WorkflowExecution, workflow_id)
            if workflow is None:
                raise ValueError(f"Workflow {workflow_id!r} disappeared")
            task = db.scalar(
                select(WorkflowTask).where(
                    WorkflowTask.workflow_id == workflow_id,
                    WorkflowTask.task_id == task_id,
                    WorkflowTask.namespace == list(namespace),
                )
            )
            if task is None:
                task = WorkflowTask(
                    workflow_id=workflow_id,
                    task_id=task_id,
                    namespace=list(namespace),
                    node_name=payload["node_name"],
                    status=status,
                )
                db.add(task)
            task.node_name = payload["node_name"]
            task.status = status
            task.input = payload["input"] if is_start else task.input
            task.output = payload["output"] if not is_start else task.output
            task.error = payload["error"]
            task.started_at = task.started_at or (now if is_start else None)
            if not is_start:
                task.completed_at = now
            workflow.updated_at = now
            return _append_project_event(db, project_id, "workflow.task", payload)

    def _association_event(
        self,
        workflow_id: str,
        project_id: str,
        namespace: tuple[str, ...],
        data: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        task_id = data.get("task_id")
        if not task_id:
            return None
        with self.sessions.begin() as db:
            execution = db.get(WorkflowExecution, workflow_id)
            session = db.get(AgentSession, str(data["session_id"]))
            if session is None or session.project_id != execution.project_id:
                raise ValueError("Workflow task session belongs to another project")
            task = db.scalar(
                select(WorkflowTask).where(
                    WorkflowTask.workflow_id == workflow_id,
                    WorkflowTask.task_id == str(task_id),
                )
            )
            if task is None:
                return None
            payload = {
                "workflow_id": workflow_id,
                "task_id": str(task_id),
                "namespace": task.namespace,
                "session_id": str(data["session_id"]),
                "turn_id": str(data["turn_id"]),
            }
            task.session_id = payload["session_id"]
            task.turn_id = payload["turn_id"]
            execution.updated_at = datetime.now(UTC)
            return _append_project_event(
                db, project_id, "workflow.task.associated", payload
            )

    def _record_workflow(
        self,
        workflow_id: str,
        project_id: str,
        kind: str,
        payload: dict[str, Any],
        *,
        create: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.sessions.begin() as db:
            if create is not None:
                db.add(
                    WorkflowExecution(
                        id=workflow_id,
                        project_id=project_id,
                        name=create["name"],
                        objective=create["objective"],
                        status="running",
                        graph=create["graph"],
                        definition_snapshot=create["definition_snapshot"],
                        inputs=create["inputs"],
                        process_id=create["process_id"],
                        host_id=create["host_id"],
                        started_at=create["started_at"],
                    )
                )
            return _append_project_event(db, project_id, kind, payload)

    def _publish(
        self, workflow_id: str, project_id: str, kind: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        with self.sessions.begin() as db:
            execution = db.get(WorkflowExecution, workflow_id)
            execution.updated_at = datetime.now(UTC)
            return _append_project_event(db, project_id, kind, payload)

    def _heartbeat(self, workflow_id: str) -> None:
        with self.sessions.begin() as db:
            execution = db.get(WorkflowExecution, workflow_id)
            if execution is not None and execution.status == "running":
                execution.updated_at = datetime.now(UTC)

    def _finish(
        self,
        workflow_id: str,
        project_id: str,
        status: str,
        *,
        outputs: Any = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        payload = {
            "workflow_id": workflow_id,
            "status": status,
            "outputs": _json_value(outputs),
            "error": error,
        }
        with self.sessions.begin() as db:
            execution = db.get(WorkflowExecution, workflow_id)
            if execution is None or execution.status in _TERMINAL:
                return {"kind": f"workflow.{status}", "payload": payload}
            execution.status = status
            execution.outputs = payload["outputs"]
            execution.error = error
            execution.completed_at = now
            execution.updated_at = now
            return _append_project_event(db, project_id, f"workflow.{status}", payload)


def _append_project_event(
    db, project_id: str, kind: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Persist an event and return its cursor without querying unrelated events."""
    event = ProjectEvent(project_id=project_id, kind=kind, payload=payload)
    db.add(event)
    db.flush()
    return {"id": event.id, "kind": kind, "payload": payload}


def graph_topology(graph: Any) -> dict[str, Any]:
    """Public helper returning a JSON-safe LangGraph graph snapshot."""
    return _topology(graph)


def _topology(graph: Any) -> dict[str, Any]:
    graph_view = graph.get_graph()
    nodes = [
        {
            "id": node.id,
            "name": node.name,
            "metadata": _json_value(node.metadata or {}),
        }
        for node in graph_view.nodes.values()
    ]
    edges = [
        {
            "source": edge.source,
            "target": edge.target,
            "conditional": bool(edge.conditional),
            "label": _json_value(edge.data),
        }
        for edge in graph_view.edges
    ]
    return {"nodes": nodes, "edges": edges}


def _json_value(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _error_text(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)
