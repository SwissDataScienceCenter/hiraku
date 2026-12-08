from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import anyio
import psij
import pytest
from click.testing import CliRunner

pytest.importorskip("mcp")

from mcp import (  # noqa: E402
    Client,
    ClientSession,
    StdioServerParameters,
    types,
)
from mcp.client.stdio import stdio_client  # noqa: E402
from mcp.server.mcpserver.exceptions import ResourceError, ToolError  # noqa: E402

from hiraku.cli import main  # noqa: E402
from hiraku.job import Submission  # noqa: E402
from hiraku.mcp import create_server  # noqa: E402
from hiraku.project import Project  # noqa: E402
from hiraku.workflows.langgraph import start_workflow  # noqa: E402


@pytest.fixture
def inline_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    async def run_inline(func, *args, **kwargs):
        return func(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", run_inline)


@pytest.fixture
def record_server(tmp_path: Path, inline_tools):
    project = Project.create(tmp_path, install_skill=False, install_mcp=False)
    project.vault.create("sources", type="context", markdown="Evidence")
    return create_server(project)


def test_studio_session_can_spawn_child_through_mcp(
    tmp_path: Path, monkeypatch
) -> None:
    project = Project.create(tmp_path, install_skill=False)
    monkeypatch.setenv("HIRAKU_STUDIO_API_URL", "https://studio.example")
    monkeypatch.setenv("HIRAKU_STUDIO_RUNNER_TOKEN", "runner-secret")
    monkeypatch.setenv("HIRAKU_STUDIO_SESSION_ID", "parent-session")

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self) -> bytes:
            return b'{"id":"child-session","status":"queued"}'

    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return Response()

    monkeypatch.setattr("hiraku.mcp.tools.urlopen", fake_urlopen)
    server = create_server(project)

    async def exercise() -> None:
        tools = {tool.name for tool in await server.list_tools()}
        assert "agent_session_spawn" in tools
        result = await server.call_tool(
            "agent_session_spawn",
            {"agent": "claude", "task": "Review relevant literature"},
        )
        assert result.structured_content == {"id": "child-session", "status": "queued"}

    asyncio.run(exercise())
    request, timeout = requests[0]
    assert request.full_url.endswith("/api/v1/runner/sessions/parent-session/children")
    assert request.get_header("Authorization") == "Bearer runner-secret"
    assert timeout == 20


def test_record_create(record_server):
    result = asyncio.run(
        record_server.call_tool(
            "record_create", {"record": {"id": "new", "type": "task"}}
        )
    )
    assert result.structured_content == {"id": "new", "fields": ["type"]}


def test_record_update(record_server):
    result = asyncio.run(
        record_server.call_tool(
            "record_update", {"record_id": "sources", "patch": {"markdown": "Updated"}}
        )
    )
    assert result.structured_content == {"id": "sources", "fields": ["markdown"]}


def test_record_show(record_server):
    result = asyncio.run(
        record_server.call_tool("record_show", {"record_id": "sources"})
    )
    assert result.structured_content["id"] == "sources"
    assert result.structured_content["markdown"] == "Evidence"


def test_record_list(record_server):
    result = asyncio.run(record_server.call_tool("record_list", {}))
    rows = result.structured_content["result"]
    assert [row["id"] for row in rows] == ["sources"]
    assert "markdown" not in rows[0]


def test_record_delete(record_server):
    result = asyncio.run(
        record_server.call_tool("record_delete", {"record_id": "sources"})
    )
    assert result.structured_content == {"deleted": "sources"}


def test_record_show_reports_tool_error(record_server):
    with pytest.raises(ToolError, match="not found"):
        asyncio.run(record_server.call_tool("record_show", {"record_id": "missing"}))


def test_resources_and_prompt(tmp_path: Path, inline_tools) -> None:
    config = Project.create(tmp_path)
    server = create_server(config)

    config.vault.create("demo/demo", type="task", title="demo")
    config.vault.create(
        "literature/literature",
        type="context",
        title="literature",
        markdown="Curated evidence",
    )

    async def exercise() -> None:
        literature = config.vault.load("literature/literature")
        catalog = list(await server.read_resource("hiraku://catalog"))[0]
        assert json.loads(catalog.content) == ["demo/demo", "literature/literature"]
        record_uri = f"hiraku://records/{quote(literature.id, safe='')}"
        assert list(await server.read_resource(record_uri))[0].content
        assert list(await server.read_resource("hiraku://records/demo%2Fdemo"))[
            0
        ].content
        with pytest.raises(ResourceError, match="'missing' not found"):
            await server.read_resource("hiraku://records/missing")
        prompt = await server.get_prompt(
            "propose_implementation",
            {
                "record_id": "demo/demo",
                "related_record_ids": "literature/literature",
            },
        )
        assert "Curated evidence" in prompt.messages[0].content.text

    asyncio.run(exercise())


def test_submit_rejects_native_local(tmp_path: Path, monkeypatch, inline_tools) -> None:
    server = create_server(Project.create(tmp_path))
    monkeypatch.setattr(
        "psij.executors.local.LocalJobExecutor.submit",
        lambda *args: pytest.fail("Native local job must not be submitted"),
    )

    async def exercise() -> None:
        with pytest.raises(ToolError):
            await server.call_tool(
                "job_submit",
                {"request": {"command": ["echo", "hello"], "executorr": "local"}},
            )
        with pytest.raises(ToolError, match="use hiraku run or the local-detached"):
            await server.call_tool(
                "job_submit",
                {"request": {"command": ["echo", "hello"], "executor": "local"}},
            )

    asyncio.run(exercise())
    assert not (tmp_path / ".hiraku/jobs").exists()


def test_job_submit_forwards_request(tmp_path, monkeypatch, inline_tools):
    from types import SimpleNamespace
    from unittest.mock import Mock

    project = Project.create(tmp_path, install_skill=False, install_mcp=False)
    job = object()
    prepare = Mock(return_value=job)
    submit = Mock(
        return_value=SimpleNamespace(
            id="job-id",
            record_id="task",
            executor="renku",
            status=SimpleNamespace(state="QUEUED"),
        )
    )
    monkeypatch.setattr("hiraku.mcp.tools.prepare_job", prepare)
    monkeypatch.setattr("hiraku.mcp.tools.submit_job", submit)
    monkeypatch.setenv("HIRAKU_RECORD_ID", "stale")
    monkeypatch.setenv("HIRAKU_JOB_ID", "stale")
    monkeypatch.setenv("HIRAKU_TEST_ENV", "forwarded")
    request = {
        "command": ["python", "train.py"],
        "record_id": "task",
        "executor": "renku",
        "executor_url": "https://example.invalid",
        "directory": str(tmp_path),
        "launcher": "single",
        "custom_attributes": {"example": "value"},
    }
    result = asyncio.run(
        create_server(project).call_tool("job_submit", {"request": request})
    )
    assert result.structured_content == {
        "id": "job-id",
        "record_id": "task",
        "executor": "renku",
        "state": "QUEUED",
    }
    assert prepare.call_args.args == (request["command"],)
    options = prepare.call_args.kwargs
    assert options["project"] is project
    assert options["record_id"] == "task"
    assert options["directory"] == tmp_path
    assert options["launcher"] == "single"
    assert options["attributes"].custom_attributes == {"example": "value"}
    assert options["env"]["HIRAKU_TEST_ENV"] == "forwarded"
    assert not {"HIRAKU_RECORD_ID", "HIRAKU_JOB_ID"} & options["env"].keys()
    submit.assert_called_once_with(
        job, project=project, executor="renku", url=request["executor_url"]
    )


def test_job_list_returns_observed_summaries(
    tmp_path, monkeypatch, caplog, inline_tools
):
    from unittest.mock import Mock

    project = Project.create(tmp_path, install_skill=False, install_mcp=False)
    entry = object()
    listing = Mock(return_value=[entry])
    observation = {
        "id": "job-id",
        "record_id": "task",
        "executor": "renku",
        "status": {"state": "UNKNOWN"},
        "observation_error": "backend unavailable",
    }
    observe = Mock(return_value=observation)
    monkeypatch.setattr(Submission, "list", listing)
    monkeypatch.setattr("hiraku.mcp.tools.observe_submission", observe)
    result = asyncio.run(
        create_server(project).call_tool("job_list", {"record_id": "task"})
    )
    assert result.structured_content["result"] == [
        {
            "id": "job-id",
            "record_id": "task",
            "executor": "renku",
            "state": "UNKNOWN",
        }
    ]
    listing.assert_called_once_with(project, record_id="task")
    observe.assert_called_once_with(entry, project)
    assert "job-id" in caplog.text and "backend unavailable" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        psij.InvalidJobException("Set the renku.launcher attribute"),
        psij.SubmitException("rnk unavailable"),
        ValueError("Unknown executor"),
        FileNotFoundError("rnk executable missing"),
    ],
)
def test_submit_exposes_expected_backend_errors(
    tmp_path, monkeypatch, error, inline_tools
):
    server = create_server(Project.create(tmp_path))

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr("hiraku.mcp.tools.submit_job", fail)

    async def exercise():
        with pytest.raises(ToolError) as caught:
            await server.call_tool(
                "job_submit", {"request": {"command": ["echo", "hello"]}}
            )
        assert str(error) in str(caught.value)

    asyncio.run(exercise())
    assert not (tmp_path / ".hiraku/jobs").exists()


def test_leaderboard_list_matches_cli_and_reads_current_definitions(
    tmp_path, monkeypatch, inline_tools
):
    project = Project.create(tmp_path, install_skill=False, install_mcp=False)
    monkeypatch.chdir(tmp_path)
    server = create_server(project)

    async def exercise():
        empty = await server.call_tool("leaderboard_list", {})
        assert empty.structured_content["result"] == []
        (project.leaderboards_dir / "local.yml").write_text(
            "source: {type: csv, path: runs.csv}\n"
        )
        (project.leaderboards_dir / "broken.yml").write_text("source: [invalid]\n")
        result = await server.call_tool("leaderboard_list", {})
        cli = CliRunner().invoke(main, ["leaderboard", "list", "--json"])
        assert cli.exit_code == 0, cli.output
        rows = result.structured_content["result"]
        assert rows == json.loads(cli.output)
        assert rows == ["broken", "local"]
        info = await server.call_tool("project_info", {})
        assert info.structured_content == project.to_dict()

    asyncio.run(exercise())


def test_runs(tmp_path: Path, inline_tools) -> None:
    config = Project.create(tmp_path)
    (config.leaderboards_dir / "default.yml").write_text(
        "source: {type: csv, path: runs.csv}\n"
        "metrics: [{name: acc, direction: maximize}]\n"
    )
    (tmp_path / "runs.csv").write_text(
        "id,record_id,metric.acc\na,task/task,0.5\nb,task/task,0.9\nc,other,0.7\nd,,1\n"
    )
    server = create_server(config)

    async def exercise() -> None:
        await server.call_tool(
            "record_create",
            {"record": {"id": "task/task", "type": "task", "title": "task"}},
        )

        async def ids(**args) -> list[str]:
            result = await server.call_tool("runs", {"record_id": "task/task", **args})
            return [run["id"] for run in result.structured_content["result"]]

        assert await ids(sort="acc") == ["b", "a"]
        assert await ids(sort="acc", ascending=True, limit=1) == ["a"]
        assert sorted(await ids(record_id=None)) == ["a", "b", "c"]
        assert await ids(
            record_id=None, include_unattributed=True, sort="acc", limit=1
        ) == ["d"]
        assert await ids(record_id=None, sort="acc", limit=1) == ["b"]
        assert await ids(include_unattributed=True, sort="acc", limit=1) == ["b"]
        with pytest.raises(ToolError, match="requires a sort"):
            await server.call_tool(
                "runs", {"record_id": "task/task", "ascending": True}
            )

    asyncio.run(exercise())


def test_stdio_session(tmp_path: Path) -> None:
    Project.create(tmp_path)

    async def exercise() -> None:
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-c",
                'from hiraku.cli import main; main(["mcp", "serve"])',
            ],
            cwd=str(tmp_path),
        )
        async with stdio_client(params) as (read, write):  # noqa: SIM117
            async with ClientSession(read, write, read_timeout_seconds=30) as client:
                await client.initialize()
                tools = await client.list_tools()
                assert "record_create" in {tool.name for tool in tools.tools}
                assert (
                    str((await client.list_resources()).resources[0].uri)
                    == "hiraku://catalog"
                )
                assert (
                    len((await client.list_resource_templates()).resource_templates)
                    == 3
                )
                assert (await client.list_prompts()).prompts[
                    0
                ].name == "propose_implementation"
                assert not (
                    await client.call_tool(
                        "record_create",
                        {
                            "record": {
                                "id": "papers/papers",
                                "type": "context",
                                "title": "papers",
                                "markdown": "Literature",
                            }
                        },
                    )
                ).is_error
                result = await client.read_resource("hiraku://catalog")
                assert json.loads(result.contents[0].text) == ["papers/papers"]
                result = await client.read_resource("hiraku://records/papers%2Fpapers")
                assert json.loads(result.contents[0].text)["id"] == "papers/papers"
                error = await client.call_tool("record_show", {"record_id": "missing"})
                assert error.is_error
                assert "missing" in error.content[0].text

    asyncio.run(exercise())


def test_cli_serves_project(tmp_path, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.chdir(tmp_path)
    missing = CliRunner().invoke(main, ["mcp", "serve"])
    assert missing.exit_code == 1
    assert "No hiraku.yml" in missing.output
    config = Project.create(tmp_path, install_skill=False)
    factory = Mock()
    monkeypatch.setattr("hiraku.mcp.create_server", factory)
    result = CliRunner().invoke(main, ["mcp", "serve"])
    assert result.exit_code == 0, result.output
    assert factory.call_args.kwargs == {}
    assert factory.call_args.args[0].path == config.path
    factory.return_value.run.assert_called_once_with(transport="stdio")


def test_workflow_graph_is_available_from_cli_and_mcp(
    tmp_path, monkeypatch, inline_tools
) -> None:
    config = Project.create(tmp_path, install_skill=False, install_mcp=False)
    server = create_server(config)

    monkeypatch.chdir(tmp_path)
    cli_result = CliRunner().invoke(main, ["workflow", "graph", "collaborative"])
    assert cli_result.exit_code == 0, cli_result.output
    assert "graph TD" in cli_result.output
    assert "draft" in cli_result.output

    templates = anyio.run(server.list_resource_templates)
    assert "hiraku://workflows/{workflow_id}/graph" in {
        template.uri_template for template in templates
    }
    resource = asyncio.run(
        server.read_resource("hiraku://workflows/collaborative/graph")
    )
    mermaid = list(resource)[0].content
    assert "graph TD" in mermaid
    assert mermaid.strip() == cli_result.output.strip()


def test_collaborative_approval_uses_mcp_elicitation(tmp_path) -> None:
    config = Project.create(tmp_path, install_skill=False)
    config.vault.create("task/task", type="task", title="task")
    started = start_workflow(
        "collaborative",
        {
            "task": "task/task",
            "rounds": 1,
            "command": ["python", "train.py"],
        },
        project=config,
    )
    requested = []

    async def elicit(_context, params):
        requested.append(params)
        return types.ElicitResult(
            action="accept",
            content={"decision": "approve"},
        )

    async def exercise() -> tuple[Any, Any]:
        async with Client(
            create_server(config),
            elicitation_callback=elicit,
        ) as client:
            approval = await client.call_tool(
                "workflow_approval",
                {
                    "workflow_session_id": started["workflow_session_id"],
                    "interrupt_id": started["interrupts"][0]["id"],
                    "proposal": "Try a larger learning rate.",
                    "response": {"event": "finish"},
                },
            )
        async with Client(create_server(config)) as client:
            resumed = await client.call_tool(
                "workflow_resume",
                {
                    "request": {
                        "workflow_session_id": started["workflow_session_id"],
                        "response": approval.structured_content,
                        "checkpoint_id": started["checkpoint_id"],
                    }
                },
            )
            return approval, resumed

    result, resumed = anyio.run(exercise)
    assert resumed.structured_content["status"] == "completed"
    assert len(requested) == 1
    assert "draft" in requested[0].message
    assert "larger learning rate" in requested[0].message
    schema = requested[0].requested_schema
    assert set(schema) <= {"type", "properties", "required", "$schema"}
    assert schema["properties"]["decision"]["enum"] == [
        "approve",
        "revise",
        "stop",
    ]
    assert set(schema["properties"]) == {"decision", "feedback"}
    assert result.structured_content == {
        "approval": {"decision": "approve"},
        "response": {"event": "finish"},
    }


def test_cancelled_collaborative_approval_leaves_run_waiting(tmp_path) -> None:
    config = Project.create(tmp_path, install_skill=False)
    config.vault.create("task/task", type="task", title="task")
    started = start_workflow(
        "collaborative",
        {
            "task": "task/task",
            "rounds": 1,
            "command": ["python", "train.py"],
        },
        project=config,
    )

    async def elicit(_context, _params):
        return types.ElicitResult(action="cancel")

    async def exercise() -> tuple[Any, Any]:
        async with Client(
            create_server(config),
            elicitation_callback=elicit,
        ) as client:
            approval = await client.call_tool(
                "workflow_approval",
                {
                    "workflow_session_id": started["workflow_session_id"],
                    "interrupt_id": started["interrupts"][0]["id"],
                    "proposal": "Try a larger learning rate.",
                    "response": {"event": "finish"},
                },
            )
            status = await client.call_tool(
                "workflow_status",
                {"workflow_session_id": started["workflow_session_id"]},
            )
            return approval, status

    approval, status = anyio.run(exercise)
    assert approval.structured_content == {"decision": "cancel"}
    assert status.structured_content["status"] == "waiting"


def test_mcp_approval_supports_other_workflows(tmp_path) -> None:
    config = Project.create(tmp_path, install_skill=False)
    directory = config.workflows_dir / "review"
    directory.mkdir()
    (directory / "workflow.py").write_text(
        "from langgraph.graph import START, END, StateGraph\n"
        "from langgraph.types import interrupt\n"
        "from typing import TypedDict\n"
        "class State(TypedDict, total=False):\n"
        "    run_id: str\n"
        "    final: str\n"
        "def input_schema():\n"
        "    return {\n"
        "        'type': 'object',\n"
        "        'properties': {},\n"
        "        'additionalProperties': False,\n"
        "    }\n"
        "def build_graph(checkpointer, *, project):\n"
        "    def review(state):\n"
        "        answer = interrupt({'approval': {'message': 'Review this'}})\n"
        "        return {'final': answer['response']['value']}\n"
        "    graph = StateGraph(State)\n"
        "    graph.add_node('review', review)\n"
        "    graph.add_edge(START, 'review')\n"
        "    graph.add_edge('review', END)\n"
        "    return graph.compile(checkpointer=checkpointer)\n",
        encoding="utf-8",
    )
    started = start_workflow("review", project=config)

    async def elicit(_context, _params):
        return types.ElicitResult(action="accept", content={"decision": "approve"})

    async def exercise():
        async with Client(create_server(config), elicitation_callback=elicit) as client:
            approval = await client.call_tool(
                "workflow_approval",
                {
                    "workflow_session_id": started["workflow_session_id"],
                    "interrupt_id": started["interrupts"][0]["id"],
                    "proposal": "Accept the value",
                    "response": {"value": "approved"},
                },
            )
            return await client.call_tool(
                "workflow_resume",
                {
                    "request": {
                        "workflow_session_id": started["workflow_session_id"],
                        "response": approval.structured_content,
                        "checkpoint_id": started["checkpoint_id"],
                    }
                },
            )

    result = anyio.run(exercise)
    assert result.structured_content["result"] == "approved"
