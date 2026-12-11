"""Optional local MCP interface to a single Hiraku project."""

from __future__ import annotations

import importlib.metadata
import json
import logging
import os
from pathlib import Path
from typing import Annotated, Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote
from urllib.request import Request, urlopen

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

logger = logging.getLogger(__name__)

INSTRUCTIONS = """\
Hiraku documents research in records (goals, hypotheses, experiments, findings),
attributes tracked runs to them, and submits commands with job_submit. Use
job_logs to read command output, job_status or job_list to inspect work, and
job_cancel to stop a job. Native LangGraph workflows run through Studio or
Python; MCP tools provide access to the scientific records, jobs, and runs used
by those workflows.
In a Hiraku Studio chat, prefer native ACP subagents for same-agent parallel
research. Use agent_session_spawn when a task needs another agent, direct
steering, independent persistence, or its own Hiraku MCP access.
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
    register_studio_tools(server)
    return server


def register_studio_tools(server: MCPServer) -> None:
    """Expose independently managed agent sessions inside a Studio chat."""
    api_url = os.environ.get("HIRAKU_STUDIO_API_URL")
    token = os.environ.get("HIRAKU_STUDIO_RUNNER_TOKEN")
    session_id = os.environ.get("HIRAKU_STUDIO_SESSION_ID")
    if not (api_url and token and session_id):
        return

    @server.tool(
        title="Delegate research to an agent",
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=False,
            open_world_hint=False,
        ),
    )
    def agent_session_spawn(
        agent: Annotated[str, Field(description="codex or claude")],
        task: Annotated[str, Field(description="The independent research task")],
    ) -> dict[str, str]:
        """Start a private child agent session in the current research chat."""
        payload = json.dumps({"agent": agent, "task": task}).encode()
        request = Request(
            f"{api_url.rstrip('/')}/api/v1/runner/sessions/"
            f"{quote(session_id, safe='')}/children",
            data=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=20) as response:
                return json.loads(response.read())
        except HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            raise ToolError(detail or "Could not start child agent session") from exc
        except URLError as exc:
            raise ToolError(f"Studio API unavailable: {exc.reason}") from exc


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


def _research_content(identifier: str, project: Project) -> str:
    """Read the same live representation for resources and tool attachments."""
    return json.dumps(project.vault.load(identifier).model_dump(mode="json"))
