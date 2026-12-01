"""Optional local MCP interface to a single Hiraku project."""

from __future__ import annotations

import importlib.metadata
import json
import logging
import os
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import (
    ResourceError,
    ToolError,
    UnexpectedResourceError,
    UnexpectedToolError,
)
from mcp.types import (
    ToolAnnotations,
)
from psij import InvalidJobException, JobAttributes, SubmitException
from pydantic import Field
from pydantic import ValidationError as PydanticValidationError
from pydantic_core import to_jsonable_python

from hiraku.record import Record, RecordUpdate

from .errors import ExecutionError, HirakuError, ValidationError
from .job import JobRequest, Submission, observe_submission, prepare_job, submit_job
from .project import Project
from .tracking import Leaderboard
from .workflows import langgraph as graph_api

logger = logging.getLogger(__name__)

INSTRUCTIONS = """\
Hiraku documents research in records (goals, hypotheses, experiments, findings),
attributes tracked runs to them, submits commands with job_submit, and runs
LangGraph workflows. For agent-launched commands, prefer job_submit and use
job_logs to read command output and job_cancel to stop a running job. Use
job_status or job_list when execution state is needed. Use workflow_start,
workflow_status, workflow_state, workflow_resume, and workflow_cancel to operate
a graph on the configured LangGraph Agent Server. Use workflow_list and
workflow_schema to discover graphs and inputs. Send interrupt responses with
workflow_resume; use workflow_feedback to persist feedback in the Agent Server
shared store.
For interactive research, start in wait mode. Present the full pending interrupt
value, including scientific rationale and hypotheses, before asking the scientist
for input. If waiting expires, retain the IDs and inspect the same thread; never
start a replacement run. For revisions use workflow_resume in wait mode; for
explicit approval use background mode. Never approve on the scientist's behalf.
Use workflow_watch for bounded live updates and workflow_state for checkpoints.
For the research graph, use workflow_steer to send natural-language guidance to
all workers or an exact worker ID. Stored feedback is not necessarily applied;
inspect subsequent progress and experiment records for acknowledgement. Do not
claim automatic notifications or immediate interruption of a running experiment.
"""


class ProjectMCP(MCPServer):
    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Any = None
    ) -> Any:
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError as exc:
            # The SDK hides unexpected messages; Hiraku's validation errors
            # tell the agent how to correct its call.
            cause = exc.__cause__
            if isinstance(cause, HirakuError | PydanticValidationError):
                raise ToolError(str(cause)) from cause
            raise

    async def read_resource(self, uri: Any, context: Any = None) -> Any:
        try:
            contents = await super().read_resource(uri, context)
        except UnexpectedResourceError as exc:
            # As for tools, keep the reason a Hiraku resource is unavailable.
            if isinstance(exc.__cause__, HirakuError):
                raise ResourceError(str(exc.__cause__)) from exc.__cause__
            raise
        return contents


def create_server(project: Project | None = None) -> ProjectMCP:
    """Create a stdio-capable server bound to a discovered or supplied project.

    The MCP SDK is a regular Hiraku dependency. Resources are read afresh on
    each request so external edits and tool mutations remain visible.
    """
    project = project or Project.discover()

    server = ProjectMCP(
        name="Hiraku",
        title="Hiraku MCP Server",
        instructions=INSTRUCTIONS,
        description=INSTRUCTIONS,
        version=importlib.metadata.version("hiraku"),
    )
    register_tools(server, project)
    return server


def register_tools(server: MCPServer, project: Project) -> None:
    """Register the project, record, execution, and tracking capabilities.

    Tools: project_info, leaderboard_list, record_list, record_show, record_create,
    record_update, record_delete, job_submit, job_list, job_status, job_logs,
    job_cancel, and runs.
    Also registers the record
    catalog and record resources, and the propose_implementation prompt.
    """

    @server.tool(
        title="Project information",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def project_info() -> dict[str, Any]:
        """Read the current project settings."""
        return Project.load(project.path).to_dict()

    @server.tool(
        title="List leaderboards",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def leaderboard_list() -> list[str]:
        """List leaderboard names, like `hiraku leaderboard list --json`."""
        return Leaderboard.list(project)

    @server.tool(
        title="List research records",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def record_list() -> list[dict[str, Any]]:
        """List research record metadata without Markdown content."""
        return [
            item.model_dump(mode="json", exclude={"markdown"})
            for item in project.vault.list()
        ]

    @server.tool(
        title="Show research record",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def record_show(
        record_id: Annotated[str, Field(description="The ID of the record to show")],
    ) -> dict[str, Any]:
        """Read the document's local fields and Markdown."""
        return project.vault.load(record_id).model_dump(mode="json")

    @server.tool(
        title="Create research record",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    def record_create(record: Record) -> dict[str, str | list[str]]:
        """Create a research record and acknowledge its ID and supplied fields."""
        project.vault.save(record)
        return {
            "id": record.id,
            "fields": sorted(record.model_fields_set - {"id"}),
        }

    @server.tool(
        title="Update research record",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=False,
        ),
    )
    def record_update(
        record_id: Annotated[str, Field(description="The ID of the record to update")],
        patch: RecordUpdate,
    ) -> dict[str, str | list[str]]:
        """Update a record and acknowledge its ID and patched fields."""
        record = project.vault.load(record_id)
        project.vault.update(record, patch)
        return {"id": record_id, "fields": sorted(patch.model_fields_set)}

    @server.tool(
        title="Delete research record",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    def record_delete(
        record_id: Annotated[str, Field(description="The ID of the record to delete")],
    ) -> dict[str, str]:
        """Delete the document at the given OKF ID."""
        project.vault.delete(record_id)
        return {"deleted": record_id}

    @server.tool(
        title="Submit job",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=False,
            open_world_hint=True,
        ),
    )
    def job_submit(request: JobRequest) -> dict[str, str | None]:
        """Submit an argv command through PSI/J and record its job history."""
        if request.executor == "local":
            raise ValidationError(
                "Native local execution cannot recover submission status; "
                "use hiraku run or the local-detached executor"
            )
        job = prepare_job(
            request.command,
            record_id=request.record_id,
            project=project,
            env={
                key: value
                for key, value in os.environ.items()
                if key not in {"HIRAKU_RECORD_ID", "HIRAKU_JOB_ID"}
            },
            directory=Path(request.directory)
            if request.directory is not None
            else None,
            launcher=request.launcher,
            attributes=JobAttributes(custom_attributes=request.custom_attributes)
            if request.custom_attributes
            else None,
        )
        try:
            entry = submit_job(
                job,
                project=project,
                executor=request.executor,
                url=request.executor_url,
            )
        except (InvalidJobException, SubmitException, ValueError, OSError) as exc:
            raise ExecutionError(str(exc)) from exc
        return {
            "id": entry.id,
            "record_id": entry.record_id,
            "executor": entry.executor,
            "state": entry.status.state,
        }

    @server.tool(
        annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True)
    )
    def job_status(
        job_id: Annotated[
            str,
            Field(min_length=1, description="Full job ID or unique nonempty prefix."),
        ],
    ) -> dict[str, Any]:
        """Sync and show status by full ID or unique nonempty prefix."""
        entry = Submission.from_prefix(project, job_id)
        entry.refresh(project)
        return entry.model_dump(
            mode="json",
            include={
                "id": True,
                "status": {"state": True, "exit_code": True, "message": True},
            },
        )

    @server.tool(
        title="Read job logs",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def job_logs(
        job_id: Annotated[
            str,
            Field(min_length=1, description="Full job ID or unique nonempty prefix."),
        ],
    ) -> dict[str, str | None]:
        """Read available stdout and stderr by full ID or unique nonempty prefix."""
        entry = Submission.from_prefix(project, job_id)
        return entry.logs(project)

    @server.tool(
        title="Cancel job",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=True,
        ),
    )
    def job_cancel(
        job_id: Annotated[
            str,
            Field(min_length=1, description="Full job ID or unique nonempty prefix."),
        ],
    ) -> dict[str, str]:
        """Cancel a job and return its ID and resulting state."""
        entry = Submission.from_prefix(project, job_id)
        entry.cancel(project)
        return {"job_id": entry.id, "state": entry.status.state}

    @server.tool(
        annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True)
    )
    def job_list(
        record_id: Annotated[
            str | None,
            Field(description="Filter to jobs attributed to this record ID."),
        ] = None,
    ) -> list[dict[str, Any]]:
        """List job summaries, refreshing and saving nonfinal submissions."""
        entries = Submission.list(project, record_id=record_id)
        results = [observe_submission(entry, project) for entry in entries]
        for result in results:
            if "observation_error" in result:
                logger.warning(
                    "Cannot sync job %s: %s", result["id"], result["observation_error"]
                )
        return [
            {
                "id": result["id"],
                "record_id": result["record_id"],
                "executor": result["executor"],
                "state": result["status"]["state"],
            }
            for result in results
        ]

    @server.tool(
        title="List tracked runs",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def runs(
        leaderboard: Annotated[
            str | None, Field(description="Leaderboard name; defaults when unique.")
        ] = None,
        record_id: Annotated[
            str | None, Field(description="Filter runs by exact record ID.")
        ] = None,
        include_unattributed: Annotated[
            bool, Field(description="Include runs without a record ID.")
        ] = False,
        sort: Annotated[
            str | None, Field(description="Metric name to sort by.")
        ] = None,
        ascending: Annotated[
            bool | None,
            Field(description="Sort direction; defaults to the metric declaration."),
        ] = None,
        limit: Annotated[
            int, Field(ge=0, description="Maximum number of runs to return.")
        ] = 100,
    ) -> list[dict[str, Any]]:
        """List attributed runs in a leaderboard, optionally filtered by record ID.

        Set include_unattributed to include runs without a record ID.
        Results are limited to 100 by default; set limit to choose another cap.

        Sorting uses plain metric names and their declared direction.
        """
        found = Leaderboard.load(project, leaderboard).list_runs(
            project,
            record_id=record_id,
            include_unattributed=include_unattributed,
            sort=sort,
            ascending=ascending,
            limit=limit,
        )
        return to_jsonable_python(found, fallback=dict)

    @server.resource("hiraku://catalog", mime_type="application/json")
    def catalog() -> str:
        """List current OKF record IDs."""
        return json.dumps([record.id for record in project.vault.list()])

    @server.resource("hiraku://records/{record_id}", mime_type="application/json")
    def record_resource(record_id: str) -> str:
        return json.dumps(project.vault.load(record_id).model_dump(mode="json"))

    @server.prompt(title="Propose implementation")
    def propose_implementation(record_id: str, related_record_ids: str = "") -> str:
        """Ground a proposal in a record and comma-separated related records."""
        record = project.vault.load(record_id)
        related = [
            project.vault.load(identifier.strip())
            for identifier in related_record_ids.split(",")
            if identifier.strip()
        ]
        evidence = "\n\n".join(f"## {item.id}\n{item.markdown}" for item in related)
        return (
            "Propose the next implementation for this research record. Cite the "
            "curated evidence, distinguish observations from assumptions, and "
            "describe validation before making changes. Discover other records "
            "through hiraku://catalog when needed.\n\n"
            f"Record: {json.dumps(record.model_dump(mode='json'))}\n\n"
            f"Related records:\n{evidence}"
        )

    @server.tool(
        title="List graphs",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def workflow_list() -> list[dict[str, Any]]:
        """List graph assistants available on the Agent Server."""
        return await graph_api.graph_list()

    @server.tool(
        title="Get graph schemas",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def workflow_schema(
        graph_id: Annotated[
            str, Field(description="Graph or assistant ID from workflow_list.")
        ],
    ) -> dict[str, Any]:
        """Get input and output schemas for a graph on the Agent Server."""
        return await graph_api.graph_schema(graph_api.GraphSchema(graph_id=graph_id))

    @server.tool(
        title="Start graph",
        annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True),
    )
    async def workflow_start(
        graph_id: Annotated[
            str, Field(description="Graph or assistant ID from workflow_list.")
        ],
        inputs: Annotated[
            dict[str, Any], Field(description="Input object for this graph.")
        ],
        mode: Literal["wait", "background"] = "wait",
        wait_seconds: Annotated[float, Field(ge=1, le=120)] = 20,
    ) -> dict[str, Any]:
        """Start a run; present any pending interrupt in full, without approving it."""
        return await graph_api.graph_start(
            graph_api.GraphStart(
                graph_id=graph_id, inputs=inputs, mode=mode, wait_seconds=wait_seconds
            )
        )

    @server.tool(
        title="Get graph status",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def workflow_status(
        thread_id: Annotated[
            str, Field(description="Thread ID returned by workflow_start.")
        ],
    ) -> dict[str, Any]:
        """Return run status and identify a workflow waiting for an interrupt."""
        return await graph_api.graph_status(graph_api.GraphThread(thread_id=thread_id))

    @server.tool(
        title="Get graph state",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def workflow_state(
        thread_id: Annotated[
            str, Field(description="Thread ID returned by workflow_start.")
        ],
    ) -> dict[str, Any]:
        """Return the latest graph state, including subgraph state."""
        return await graph_api.graph_state(graph_api.GraphThread(thread_id=thread_id))

    @server.tool(
        title="Resume graph",
        annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True),
    )
    async def workflow_resume(
        graph_id: Annotated[str, Field(description="Graph ID used to start the run.")],
        thread_id: Annotated[
            str, Field(description="Thread ID returned by workflow_start.")
        ],
        response: Annotated[
            Any, Field(description="Response to the pending interrupt.")
        ],
        interrupt_id: str | None = None,
        mode: Literal["wait", "background"] = "wait",
        wait_seconds: Annotated[float, Field(ge=1, le=120)] = 20,
    ) -> dict[str, Any]:
        """
        Resume the same thread.
        Wait for revisions and use background for approved long runs.
        """
        return await graph_api.graph_resume(
            graph_api.GraphResume(
                graph_id=graph_id,
                thread_id=thread_id,
                response=response,
                interrupt_id=interrupt_id,
                mode=mode,
                wait_seconds=wait_seconds,
            )
        )

    @server.tool(
        title="Cancel graph run",
        annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True),
    )
    async def workflow_cancel(
        thread_id: Annotated[
            str, Field(description="Thread ID returned by workflow_start.")
        ],
        run_id: Annotated[
            str,
            Field(description="Run ID returned by workflow_start or workflow_status."),
        ],
    ) -> dict[str, Any]:
        """Interrupt a currently running LangGraph run."""
        return await graph_api.graph_cancel(
            graph_api.GraphCancel(thread_id=thread_id, run_id=run_id)
        )

    @server.tool(
        title="Store graph feedback",
        annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True),
    )
    async def workflow_feedback(
        namespace: Annotated[
            list[str], Field(description="Shared-store namespace.", min_length=1)
        ],
        key: Annotated[str, Field(description="Unique key for this feedback item.")],
        value: Annotated[
            dict[str, Any], Field(description="Feedback object to persist.")
        ],
    ) -> dict[str, Any]:
        """Persist feedback in the Agent Server shared store."""
        return await graph_api.graph_feedback(
            graph_api.GraphFeedback(namespace=namespace, key=key, value=value)
        )

    @server.tool(
        title="Watch graph run",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def workflow_watch(
        thread_id: str,
        run_id: str,
        wait_seconds: Annotated[float, Field(ge=1, le=60)] = 15,
        max_events: Annotated[int, Field(ge=1, le=100)] = 20,
        last_event_id: str | None = None,
    ) -> dict[str, Any]:
        """Read a bounded batch of events without cancelling the run."""
        return await graph_api.graph_watch(
            graph_api.GraphWatch(
                thread_id=thread_id,
                run_id=run_id,
                wait_seconds=wait_seconds,
                max_events=max_events,
                last_event_id=last_event_id,
            )
        )

    @server.tool(
        title="Steer research",
        annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True),
    )
    async def workflow_steer(
        thread_id: str,
        message: Annotated[str, Field(min_length=1, max_length=8000)],
        target: str = "*",
    ) -> dict[str, Any]:
        """Record guidance for the research graph's next observation boundary.

        Target '*' broadcasts; otherwise use an exact worker ID. This does not
        interrupt an active job or change approved evaluation rules or budgets.
        """
        state = await graph_api.graph_state(graph_api.GraphThread(thread_id=thread_id))
        campaign_id = state.get("values", {}).get("campaign_id")
        if not campaign_id:
            raise ValidationError(
                "Research campaign has not been approved; revise its proposal instead"
            )
        result = await graph_api.graph_feedback(
            graph_api.GraphFeedback(
                namespace=["research", thread_id, "feedback"],
                key=uuid4().hex,
                value={"message": message, "target": target},
            )
        )
        return {
            **result,
            "thread_id": thread_id,
            "target": target,
            "message": "Stored; application is pending worker observation.",
        }
