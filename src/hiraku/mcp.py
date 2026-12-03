"""Optional local MCP interface to a single Hiraku project."""

from __future__ import annotations

import importlib.metadata
import json
import logging
import os
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from mcp.server.mcpserver import Elicit, ElicitationResult, MCPServer, Resolve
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
from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError
from pydantic_core import to_jsonable_python

from hiraku.record import Record, RecordUpdate

from .errors import ExecutionError, HirakuError, ValidationError
from .job import JobRequest, Submission, observe_submission, prepare_job, submit_job
from .project import Project
from .tracking import Leaderboard
from .workflows import sessions as workflow_session_index
from .workflows.langgraph import (
    WorkflowResume,
    WorkflowStart,
    workflow_ids,
    workflow_mermaid,
)
from .workflows.langgraph import add_hypothesis as langgraph_add_hypothesis
from .workflows.langgraph import continue_session as langgraph_continue
from .workflows.langgraph import pause_session as langgraph_pause
from .workflows.langgraph import resume_workflow as resume_langgraph_workflow
from .workflows.langgraph import start_workflow as start_langgraph_workflow
from .workflows.langgraph import stop_session as langgraph_stop
from .workflows.langgraph import workflow_details as langgraph_workflow_details
from .workflows.langgraph import workflow_status as langgraph_workflow_status

logger = logging.getLogger(__name__)
SessionId = Annotated[str, Field(description="Workflow session ID.")]

INSTRUCTIONS = """\
Hiraku documents research in records (goals, hypotheses, experiments, findings),
attributes tracked runs to them, submits commands with job_submit, and runs
LangGraph workflows. For agent-launched commands, prefer job_submit and use
job_logs to read command output and job_cancel to stop a running job. Use
job_status or job_list when execution state is needed. Use workflow_start,
workflow_status, and workflow_resume
to operate a workflow. When an interrupt requests approval, workflow_approval opens
a structured MCP elicitation and waits for the user's answer.
"""


class WorkflowApproval(BaseModel):
    model_config = ConfigDict(
        json_schema_extra=lambda schema: schema.pop("title", None)
    )

    decision: Literal["approve", "revise", "stop"] = Field(
        description="Whether to approve, request a revision, or stop."
    )
    feedback: str = Field(default="", description="Optional revision feedback.")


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
    register_workflow_tools(server, project)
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
        return _research_content(unquote(record_id), project)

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


def register_workflow_tools(server: MCPServer, project: Project) -> None:
    """Register workflow discovery, execution, sessions, and approval.

    Tools: workflow_list, workflow_start, workflow_status, workflow_resume, and
    workflow_approval. Also registers workflow definition and graph resources.
    """
    path = project.path

    def pending_approval(
        workflow_session_id: str, interrupt_id: str | None = None
    ) -> dict[str, Any]:
        status = langgraph_workflow_status(workflow_session_id, project=project())
        interrupts = status["interrupts"]
        if status["status"] != "waiting" or len(interrupts) != 1:
            raise ValidationError("Workflow must have exactly one pending interrupt")
        pending = interrupts[0]
        if interrupt_id is not None and pending["id"] != interrupt_id:
            raise ValidationError("Workflow interrupt has changed")
        value = pending["value"]
        if not isinstance(value, dict) or not isinstance(value.get("approval"), dict):
            raise ValidationError(
                "The current workflow interrupt does not request approval"
            )
        return pending

    def project() -> Project:
        return Project.load(path)

    def workflow_list() -> list[dict[str, Any]]:
        return langgraph_workflow_details(project=project())

    def workflow_start(request: WorkflowStart) -> dict[str, Any]:
        return start_langgraph_workflow(
            request.workflow_id,
            request.arguments,
            project=project(),
            detach=request.detach,
        )

    def workflow_status(
        workflow_session_id: Annotated[
            str, Field(description="Workflow session ID returned by workflow_start.")
        ],
    ) -> dict[str, Any]:
        return langgraph_workflow_status(workflow_session_id, project=project())

    def workflow_resume(request: WorkflowResume) -> dict[str, Any]:
        return resume_langgraph_workflow(
            request.workflow_session_id,
            request.response,
            project=project(),
            checkpoint_id=request.checkpoint_id,
            detach=request.detach,
        )

    def resolve_workflow_approval(
        workflow_session_id: str,
        interrupt_id: str,
        proposal: str,
        response: dict[str, Any],
    ) -> Elicit[WorkflowApproval]:
        pending = pending_approval(workflow_session_id, interrupt_id)
        approval = pending["value"]["approval"]
        return Elicit(
            message=(
                f"{approval.get('message', 'Review the proposed workflow action.')}\n\n"
                f"{proposal}\n\nWorkflow response: "
                f"{json.dumps(response, sort_keys=True)}"
                "\n\nChoose approve, revise, or stop."
            ),
            schema=WorkflowApproval,
        )

    def workflow_approval(
        workflow_session_id: Annotated[
            str, Field(description="Workflow session ID returned by workflow_start.")
        ],
        proposal: Annotated[
            str, Field(description="Concise proposal or result to show the user.")
        ],
        interrupt_id: Annotated[str, Field(description="Current interrupt ID.")],
        response: Annotated[dict[str, Any], Field(description="Response to approve.")],
        approval: Annotated[
            ElicitationResult[WorkflowApproval], Resolve(resolve_workflow_approval)
        ],
    ) -> dict[str, Any]:
        """Ask the user to resolve an approval request in the current interrupt."""
        if approval.action == "accept":
            pending_approval(workflow_session_id, interrupt_id)
            result = {
                "approval": {
                    "decision": approval.data.decision,
                    **(
                        {"feedback": approval.data.feedback}
                        if approval.data.feedback
                        else {}
                    ),
                }
            }
            if approval.data.decision == "approve":
                result["response"] = response
            return result
        return {"decision": approval.action}

    workflow_approval.__annotations__["approval"] = Annotated[
        ElicitationResult[WorkflowApproval], Resolve(resolve_workflow_approval)
    ]

    def workflow_sessions(
        parent: Annotated[
            str | None, Field(description="Only the sessions this one started.")
        ] = None,
    ) -> list[dict[str, Any]]:
        return [
            {key: value for key, value in entry.items() if key != "arguments"}
            for entry in workflow_session_index.sessions(project(), parent=parent)
        ]

    def workflow_pause(workflow_session_id: SessionId) -> dict[str, Any]:
        return langgraph_pause(workflow_session_id, project=project())

    def workflow_continue(workflow_session_id: SessionId) -> dict[str, Any]:
        return langgraph_continue(workflow_session_id, project=project())

    def workflow_stop(workflow_session_id: SessionId) -> dict[str, Any]:
        return langgraph_stop(workflow_session_id, project=project(), by="harness")

    def workflow_guide(
        workflow_session_id: SessionId,
        text: Annotated[str, Field(min_length=1, description="The guidance.")],
    ) -> dict[str, Any]:
        current = project()
        if workflow_session_index.load(current, workflow_session_id) is None:
            raise ValidationError(
                f"Workflow session {workflow_session_id!r} was not found"
            )
        note = workflow_session_index.add_guidance(
            current, workflow_session_id, text, by="harness"
        )
        workflow_session_index.append_event(
            current, workflow_session_id, "guidance.added", note=note["id"], text=text
        )
        return note

    def workflow_add_hypothesis(
        workflow_session_id: SessionId,
        hypothesis: Annotated[
            dict[str, Any],
            Field(
                description="For the research workflow: record_id, summary, "
                "hypothesis, expected, change, and optionally parent."
            ),
        ],
    ) -> dict[str, Any]:
        return langgraph_add_hypothesis(
            workflow_session_id, hypothesis, project=project()
        )

    for function, title, description, read_only in (
        (
            workflow_sessions,
            "List workflow sessions",
            "List workflow sessions with their runner status and what they wait "
            "for; a study's experiment sessions name it as `parent`.",
            True,
        ),
        (
            workflow_pause,
            "Pause workflow session",
            "Pause a running session after its current step.",
            False,
        ),
        (
            workflow_continue,
            "Continue workflow session",
            "Go on with a paused, stopped, failed or queued session in a "
            "background runner.",
            False,
        ),
        (
            workflow_stop,
            "Stop workflow session",
            "Stop a session, the sessions it started, and the jobs they submitted.",
            False,
        ),
        (
            workflow_guide,
            "Guide workflow session",
            "Give guidance that the session's next step asking for an answer "
            "receives with its instruction.",
            False,
        ),
        (
            workflow_add_hypothesis,
            "Add hypothesis",
            "Add a hypothesis to a running study; it runs as a new experiment.",
            False,
        ),
    ):
        server.add_tool(
            function,
            title=title,
            description=description,
            annotations=ToolAnnotations(read_only_hint=read_only),
        )
    server.add_tool(
        workflow_list,
        title="List workflows",
        description="List project LangGraph workflows.",
        annotations=ToolAnnotations(read_only_hint=True),
    )
    server.add_tool(
        workflow_start,
        title="Start workflow",
        description=(
            "Start a LangGraph workflow and return its interrupt or final result."
        ),
        annotations=ToolAnnotations(read_only_hint=False),
    )
    server.add_tool(
        workflow_status,
        title="Check workflow status",
        description=(
            "Inspect a checkpointed LangGraph workflow run without advancing it."
        ),
        annotations=ToolAnnotations(read_only_hint=True),
    )
    server.add_tool(
        workflow_resume,
        title="Resume workflow",
        description="Resume a paused LangGraph run with the response to its interrupt.",
        annotations=ToolAnnotations(read_only_hint=False),
    )
    server.add_tool(
        workflow_approval,
        title="Request workflow approval",
        description=(
            "Open a structured MCP approval prompt when the current workflow "
            "interrupt declares an approval request. Supply the current interrupt "
            "ID and proposed response; pass its result to workflow_resume."
        ),
        annotations=ToolAnnotations(read_only_hint=False),
    )

    @server.resource(
        "hiraku://workflows/{workflow_id}",
        name="workflow",
        description="Markdown definition for a project LangGraph workflow",
        mime_type="text/markdown",
    )
    def workflow_resource(workflow_id: str) -> str:
        current = project()
        if workflow_id not in workflow_ids(project=current):
            raise ResourceError(f"Unknown workflow {workflow_id!r}")
        markdown_path = current.workflows_dir / workflow_id / "workflow.md"
        if not markdown_path.is_file():
            return ""
        return markdown_path.read_text(encoding="utf-8").strip()

    @server.resource(
        "hiraku://workflows/{workflow_id}/graph",
        name="workflow_graph",
        description="LangGraph workflow topology as Mermaid text",
        mime_type="text/vnd.mermaid",
    )
    def workflow_graph_resource(workflow_id: str) -> str:
        return workflow_mermaid(workflow_id, project=project())


def _research_content(identifier: str, project: Project) -> str:
    """Read the same live representation for resources and tool attachments."""
    return json.dumps(project.vault.load(identifier).model_dump(mode="json"))
