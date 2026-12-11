"""Declarative workflow validation and deterministic mock ACP execution."""

import asyncio
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import create_engine, select

from hiraku.errors import ValidationError
from hiraku.studio.api import create_app
from hiraku.studio.database import (
    ProjectRow,
    WorkflowExecution,
    WorkflowTask,
)
from hiraku.studio.workflow_context import WorkflowContext
from hiraku.workflows.declarative import (
    compile_workflow,
    merge_step_outputs,
    parse_workflow_yaml,
    validate_workflow_inputs,
)

_FIXTURE = Path(__file__).parents[1] / "fixtures" / "acp" / "mock_agent.py"
_DEFINITION = (
    Path(__file__).parents[2] / "examples" / "workflows" / "hypothesis_refinement.yaml"
)


def test_workflow_definition_validates_graph_and_references() -> None:
    definition = parse_workflow_yaml(_DEFINITION.read_text(encoding="utf-8"))
    assert len(definition.steps) == 4
    assert validate_workflow_inputs(definition, {"objective": "test"}) == {
        "objective": "test"
    }
    with pytest.raises(ValidationError, match="Unknown workflow input"):
        validate_workflow_inputs(definition, {"other": "test"})

    invalid = _DEFINITION.read_text(encoding="utf-8").replace(
        "{{ inputs.objective }}", "{{ __import__('os').system('id') }}"
    )
    with pytest.raises(ValidationError, match="Unsupported template expression"):
        parse_workflow_yaml(invalid)


def test_parallel_output_reducer_rejects_conflicting_step_writes() -> None:
    assert merge_step_outputs({"review": "a"}, {"methodology": "b"}) == {
        "review": "a",
        "methodology": "b",
    }
    with pytest.raises(ValueError, match="conflicting output"):
        merge_step_outputs({"same": "a"}, {"same": "b"})


def test_compiled_definition_uses_parallel_join_and_reused_named_agent() -> None:
    async def run() -> None:
        definition = parse_workflow_yaml(_DEFINITION.read_text(encoding="utf-8"))
        calls: list[tuple[str, str, float, float]] = []
        sessions: dict[str, str] = {}

        class FakeContext:
            async def ask(self, agent_name: str, prompt: str, *, step_id: str) -> str:
                session = sessions.setdefault(agent_name, f"session:{agent_name}")
                started = asyncio.get_running_loop().time()
                if step_id in {"review", "methodology"}:
                    await asyncio.sleep(0.04)
                finished = asyncio.get_running_loop().time()
                calls.append((step_id, session, started, finished))
                return f"{step_id} output from {prompt}"

        graph = compile_workflow(definition, FakeContext(), checkpointer=MemorySaver())
        result = await graph.ainvoke(
            {"inputs": {"objective": "test objective"}, "steps": {}},
            {"configurable": {"thread_id": "declarative-test"}},
        )
        by_step = {step: (session, start, end) for step, session, start, end in calls}
        assert by_step["design"][0] == by_step["refine"][0]
        assert by_step["review"][1] < by_step["methodology"][2]
        assert by_step["methodology"][1] < by_step["review"][2]
        assert by_step["refine"][1] >= max(
            by_step["review"][2], by_step["methodology"][2]
        )
        assert result["outputs"]["refined"].startswith("refine output from")

    asyncio.run(run())


def test_declarative_hypothesis_workflow_runs_through_mock_acp(
    tmp_path, monkeypatch
) -> None:
    async def run() -> None:
        root = tmp_path / "project"
        root.mkdir()
        (root / "hiraku.yml").write_text("{}\n")
        subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
        subprocess.run(
            ["git", "-C", str(root), "config", "user.email", "test@example.com"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(root), "config", "user.name", "Test"], check=True
        )
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(root), "commit", "-m", "initial"],
            check=True,
            capture_output=True,
        )
        engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite'}")
        app = create_app(engine=engine)
        with app.state.sessions.begin() as db:
            db.add(
                ProjectRow(
                    id="project",
                    name="Workflow monitor",
                    root_path=str(root),
                    agent_settings={"mock": True},
                )
            )
        monkeypatch.setenv(
            "HIRAKU_STUDIO_MOCK_ACP_COMMAND",
            f"{shlex.quote(sys.executable)} {shlex.quote(str(_FIXTURE))}",
        )
        definition = parse_workflow_yaml(_DEFINITION.read_text(encoding="utf-8"))
        workflow_id = "declarative-hypothesis-test"
        async with WorkflowContext(
            "project",
            name=definition.name,
            objective="Test a hypothesis",
            workflow_id=workflow_id,
            session_factory=app.state.sessions,
            manager=app.state.agent_manager,
        ) as context:
            for name, agent in definition.agents.items():
                context.define_agent(name, agent=agent.agent, title=agent.title or name)
            graph = compile_workflow(
                definition, context, checkpointer=context.checkpointer
            )
            try:
                async for _event in context.stream(
                    graph,
                    {"inputs": {"objective": "Test a hypothesis"}, "steps": {}},
                    definition_snapshot=definition.model_dump(
                        mode="json", by_alias=True
                    ),
                ):
                    pass

                with app.state.sessions() as db:
                    execution = db.get(WorkflowExecution, workflow_id)
                    tasks = list(
                        db.scalars(
                            select(WorkflowTask)
                            .where(WorkflowTask.workflow_id == workflow_id)
                            .order_by(WorkflowTask.started_at)
                        )
                    )
                assert execution is not None
                assert execution.status == "completed"
                assert execution.definition_snapshot["id"] == definition.id
                by_name = {task.node_name: task for task in tasks}
                assert set(by_name) == {
                    "design",
                    "review",
                    "methodology",
                    "refine",
                    "__collect_outputs",
                }
                assert by_name["design"].session_id == by_name["refine"].session_id
                review = by_name["review"]
                methodology = by_name["methodology"]
                assert review.started_at < methodology.completed_at
                assert methodology.started_at < review.completed_at
                assert by_name["refine"].started_at >= max(
                    review.completed_at, methodology.completed_at
                )
                assert all(task.status == "completed" for task in tasks)
                assert all(
                    task.session_id and task.turn_id
                    for task in tasks
                    if task.node_name in {"design", "review", "methodology", "refine"}
                )
            finally:
                with app.state.sessions() as db:
                    session_ids = set(
                        db.scalars(
                            select(WorkflowTask.session_id).where(
                                WorkflowTask.workflow_id == workflow_id,
                                WorkflowTask.session_id.is_not(None),
                            )
                        )
                    )
                await asyncio.gather(
                    *(
                        app.state.agent_sessions.cancel(session_id)
                        for session_id in session_ids
                    ),
                    return_exceptions=True,
                )
                engine.dispose()

    asyncio.run(run())
