"""Optional local MCP interface to a single Hiraku project."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Annotated, Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import (
    ToolAnnotations,
)
from psij import InvalidJobException, JobAttributes, SubmitException
from pydantic import Field
from pydantic_core import to_jsonable_python

from hiraku.record import Record, RecordUpdate

from ..errors import ExecutionError, ValidationError
from ..job import JobRequest, Submission, observe_submission, prepare_job, submit_job
from ..project import Project
from ..tracking import Leaderboard

logger = logging.getLogger(__name__)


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
