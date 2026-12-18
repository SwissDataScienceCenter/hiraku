"""Native LangGraph execution monitoring integration tests."""

import asyncio
import os
import shlex
import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TypedDict

from fastapi.testclient import TestClient
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import create_engine, select

from hiraku.agents.runtime import AgentSessions
from hiraku.persistence.database import (
    AgentSession,
    ProjectEvent,
    ProjectRow,
    WorkflowExecution,
    WorkflowTask,
)
from hiraku.studio.server import create_app
from hiraku.workflows.monitor import Workflows, associate_current_task

MOCK_AGENT = Path(__file__).parents[1] / "fixtures" / "acp" / "mock_agent.py"


class _ParallelState(TypedDict, total=False):
    seed: int
    proposal: str
    review: str
    final: str


def _setup(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "hiraku.yml").write_text("name: Workflow monitor\n")
    subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(root), "config", "user.email", "test@example.com"],
        check=True,
    )
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(root), "commit", "-m", "initial"],
        check=True,
        capture_output=True,
    )
    database = tmp_path / "studio.sqlite"
    engine = create_engine(f"sqlite:///{database}", connect_args={"timeout": 2})
    app = create_app(engine=engine)
    with app.state.sessions.begin() as db:
        db.add(
            ProjectRow(
                id="project",
                name="Workflow monitor",
                root_path=str(root),
                agent_settings={"codex": True},
            )
        )
    monkeypatch.setenv(
        "HIRAKU_STUDIO_CODEX_ACP_COMMAND",
        f"{shlex.quote(sys.executable)} {shlex.quote(str(MOCK_AGENT))}",
    )
    return app, engine, database, root


def test_native_parallel_tasks_persist_and_replay_after_refresh(tmp_path, monkeypatch):
    async def run():
        app, engine, database, root = _setup(tmp_path, monkeypatch)
        session_factory = app.state.sessions
        with session_factory.begin() as db:
            db.add_all(
                [
                    AgentSession(
                        id="designer-session",
                        project_id="project",
                        agent="codex",
                        title="Designer",
                        status="active",
                    ),
                    AgentSession(
                        id="reviewer-session",
                        project_id="project",
                        agent="codex",
                        title="Reviewer",
                        status="active",
                    ),
                ]
            )

        async def design(_state):
            associate_current_task(session_id="designer-session", turn_id="turn-design")
            await asyncio.sleep(0.03)
            return {"proposal": "hypothesis"}

        async def review(_state):
            associate_current_task(session_id="reviewer-session", turn_id="turn-review")
            await asyncio.sleep(0.03)
            return {"review": "sound"}

        async def refine(state):
            return {"final": f"{state['proposal']} / {state['review']}"}

        builder = StateGraph(_ParallelState)
        builder.add_node("design", design)
        builder.add_node("review", review)
        builder.add_node("refine", refine)
        builder.add_edge(START, "design")
        builder.add_edge(START, "review")
        builder.add_edge(["design", "review"], "refine")
        builder.add_edge("refine", END)
        checkpoint_path = tmp_path / "workflow-checkpoints.sqlite"
        async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
            graph = builder.compile(checkpointer=saver)
            monitor = Workflows(session_factory, heartbeat_interval=0.02)
            events = [
                event
                async for event in monitor.stream(
                    project_id="project",
                    name="Parallel test",
                    objective="Check concurrent work",
                    graph=graph,
                    inputs={"seed": 1},
                    config={"configurable": {"thread_id": "parallel-test"}},
                )
            ]
        workflow_id = events[0]["payload"]["workflow_id"]
        with session_factory() as db:
            execution = db.get(WorkflowExecution, workflow_id)
            tasks = list(
                db.scalars(
                    select(WorkflowTask).where(WorkflowTask.workflow_id == workflow_id)
                )
            )
            task_event = db.scalar(
                select(ProjectEvent)
                .where(
                    ProjectEvent.project_id == "project",
                    ProjectEvent.kind == "workflow.task",
                )
                .order_by(ProjectEvent.id)
                .limit(1)
            )
        assert execution is not None and execution.status == "completed"
        assert execution.outputs["final"] == "hypothesis / sound"
        assert {task.node_name for task in tasks} == {"design", "review", "refine"}
        assert all(task.status == "completed" for task in tasks)
        assert {task.session_id for task in tasks if task.session_id} == {
            "designer-session",
            "reviewer-session",
        }
        assert {task.turn_id for task in tasks if task.turn_id} == {
            "turn-design",
            "turn-review",
        }
        assert task_event is not None

        client = TestClient(app)
        listing = client.get("/api/v1/projects/project/workflows").json()
        assert listing["items"][0]["id"] == workflow_id
        assert listing["items"][0]["participating_agents"]
        detail = client.get(f"/api/v1/projects/project/workflows/{workflow_id}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["graph"]["edges"]
        assert len(body["participating_agents"]) == 2
        assert body["event_cursor"] >= task_event.id
        with client.stream(
            "GET",
            "/api/v1/projects/project/events/stream",
            params={"after": 0},
            headers={"Last-Event-ID": str(task_event.id - 1)},
        ) as response:
            assert response.status_code == 200
            lines = iter(response.iter_lines())
            assert next(lines) == f"id: {task_event.id}"
            assert next(lines).startswith("data: ")

        refreshed_engine = create_engine(f"sqlite:///{database}")
        refreshed = create_app(engine=refreshed_engine)
        with TestClient(refreshed) as refreshed_client:
            restored = refreshed_client.get(
                f"/api/v1/projects/project/workflows/{workflow_id}"
            ).json()
        assert restored["status"] == "completed"
        assert restored["outputs"]["final"] == "hypothesis / sound"
        refreshed_engine.dispose()
        engine.dispose()

    asyncio.run(run())


def test_mock_acp_turn_association_is_stable(tmp_path, monkeypatch):
    async def run():
        app, engine, _database, _root = _setup(tmp_path, monkeypatch)
        sessions = AgentSessions(app.state.agent_manager, poll_interval=0.03)
        workflow_id = "stable-workflow"
        session = await sessions.create(
            project_id="project",
            agent="codex",
            title="Workflow designer",
            idempotency_key=f"{workflow_id}:agent:designer",
        )
        turn_id = f"{workflow_id}:turn:design"

        async def design(_state):
            associate_current_task(session_id=session.id, turn_id=turn_id)
            result = await sessions.ask(
                session_id=session.id,
                text="Draft a falsifiable hypothesis",
                client_id=turn_id,
                timeout=10,
            )
            return {"response": result.response}

        builder = StateGraph(dict)
        builder.add_node("design", design)
        builder.add_edge(START, "design")
        builder.add_edge("design", END)
        try:
            async for _event in Workflows(app.state.sessions).stream(
                project_id="project",
                name="Mock ACP integration",
                graph=builder.compile(),
                inputs={},
                workflow_id=workflow_id,
            ):
                pass

            with app.state.sessions() as db:
                task = db.scalar(
                    select(WorkflowTask).where(WorkflowTask.workflow_id == workflow_id)
                )
            assert task is not None
            assert task.session_id == session.id
            assert task.turn_id == turn_id
            assert (
                await sessions.wait_for_turn(
                    session_id=session.id, client_id=turn_id, timeout=1
                )
            ).status == "completed"
        finally:
            status = (await sessions.inspect(session.id))["status"]
            if status in {"starting", "active"}:
                await sessions.cancel(session.id)
            async with asyncio.timeout(8):
                while (await sessions.inspect(session.id))["status"] not in {
                    "completed",
                    "failed",
                    "cancelled",
                    "interrupted",
                }:
                    await asyncio.sleep(0.05)
            engine.dispose()

    asyncio.run(run())


def test_native_interrupt_is_not_reported_as_completed(tmp_path, monkeypatch):
    async def run():
        app, engine, _database, _root = _setup(tmp_path, monkeypatch)

        async def approval(_state):
            interrupt({"approval": "required"})
            return {"approved": True}

        class _InterruptState(TypedDict, total=False):
            approved: bool

        builder = StateGraph(_InterruptState)
        builder.add_node("approval", approval)
        builder.add_edge(START, "approval")
        builder.add_edge("approval", END)
        async with AsyncSqliteSaver.from_conn_string(
            str(tmp_path / "interrupt-checkpoints.sqlite")
        ) as saver:
            events = [
                event
                async for event in Workflows(app.state.sessions).stream(
                    project_id="project",
                    name="Approval pause",
                    graph=builder.compile(checkpointer=saver),
                    inputs={},
                    config={"configurable": {"thread_id": "approval-pause"}},
                )
            ]
        assert events[-1]["kind"] == "workflow.interrupted"
        with app.state.sessions() as db:
            workflow = db.get(WorkflowExecution, events[0]["payload"]["workflow_id"])
        assert workflow is not None and workflow.status == "interrupted"
        engine.dispose()

    asyncio.run(run())


def test_failed_tasks_are_persisted_and_abandoned_runs_are_stale(tmp_path, monkeypatch):
    async def run():
        app, engine, _database, _root = _setup(tmp_path, monkeypatch)

        async def broken(_state):
            raise RuntimeError("deterministic node failure")

        class _FailureState(TypedDict, total=False):
            value: str

        builder = StateGraph(_FailureState)
        builder.add_node("broken", broken)
        builder.add_edge(START, "broken")
        builder.add_edge("broken", END)
        try:
            async for _event in Workflows(app.state.sessions).stream(
                project_id="project",
                name="Failed task",
                graph=builder.compile(),
                inputs={},
                workflow_id="failed-workflow",
            ):
                pass
        except RuntimeError as exc:
            assert str(exc) == "deterministic node failure"
        else:
            raise AssertionError("The node error should reach the caller")

        with app.state.sessions.begin() as db:
            execution = db.get(WorkflowExecution, "failed-workflow")
            execution.status = "running"
            execution.process_id = os.getpid() + 100
            execution.host_id = socket.gethostname()
            execution.updated_at = datetime.now(UTC) - timedelta(minutes=2)

        with TestClient(app) as client:
            response = client.get("/api/v1/projects/project/workflows/failed-workflow")
        assert response.status_code == 200
        assert response.json()["status"] == "stale"
        with app.state.sessions() as db:
            task = db.scalar(
                select(WorkflowTask).where(
                    WorkflowTask.workflow_id == "failed-workflow"
                )
            )
        assert task is not None and task.status == "failed"
        assert task.error == "deterministic node failure"
        engine.dispose()

    asyncio.run(run())
