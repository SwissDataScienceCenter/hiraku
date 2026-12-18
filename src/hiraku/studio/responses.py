"""Serialize Studio database rows and local Hiraku records for HTTP responses."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..persistence.database import AgentSession, JobRow, Message
from ..record import Record, Vault


class OperationResponse(BaseModel):
    id: str | None = None
    session_id: str | None = None
    status: str


class HealthResponse(BaseModel):
    status: Literal["ok"]


class SettingsUpdateResponse(BaseModel):
    data_dir: str | None = None
    status: str | None = None
    restart_required: str | None = None


class ProjectResponse(BaseModel):
    id: str
    name: str
    path: str
    created_at: str | None = None


class SessionResponse(BaseModel):
    id: str
    project_id: str
    agent: str
    title: str
    objective: str
    status: Literal[
        "queued",
        "starting",
        "active",
        "cancel_requested",
        "completed",
        "failed",
        "cancelled",
        "interrupted",
    ]
    waiting_for_input: bool = False
    is_generating: bool = False
    event_cursor: int = 0
    active_prompt_ids: list[str] = Field(default_factory=list)
    native_session_id: str | None = None
    worktree_path: str | None = None
    parent_session_id: str | None = None
    created_at: str
    updated_at: str


class JobResponse(BaseModel):
    id: str
    record_id: str | None = None
    executor: str
    command: list[str]
    state: str
    result: dict[str, Any]
    updated_at: str


class MetricResponse(BaseModel):
    name: str
    direction: Literal["minimize", "maximize"] | None = None


class LeaderboardResponse(BaseModel):
    name: str
    source_type: str
    metrics: list[MetricResponse] | None = None


class AgentAvailabilityResponse(BaseModel):
    name: str
    registered: bool
    status: Literal["installed", "configured", "launchable", "unavailable"]
    source: str | None = None
    reason: str | None = None


class RuntimeResponse(BaseModel):
    id: str
    name: str
    online: bool
    agents: dict[str, Literal["installed", "configured", "launchable", "unavailable"]]
    agent_details: dict[str, AgentAvailabilityResponse]
    enabled_agents: dict[str, bool]


class AgentSettingsResponse(BaseModel):
    agents: dict[str, bool]


class ProjectEventResponse(BaseModel):
    id: int
    kind: str
    payload: dict[str, Any]
    created_at: str


class WorkflowTaskResponse(BaseModel):
    id: int
    task_id: str
    namespace: list[str]
    node_name: str
    status: str
    input: Any = None
    output: Any = None
    error: str | None = None
    session_id: str | None = None
    turn_id: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


class WorkflowParticipantResponse(BaseModel):
    id: str
    title: str
    agent: str


class WorkflowResponse(BaseModel):
    id: str
    project_id: str
    name: str
    objective: str
    status: str
    started_at: str
    completed_at: str | None = None
    updated_at: str
    process_id: int
    host_id: str
    participating_agents: list[WorkflowParticipantResponse] = []
    graph: dict[str, Any] | None = None
    definition_snapshot: dict[str, Any] | None = None
    inputs: Any = None
    outputs: Any = None
    error: str | None = None
    tasks: list[WorkflowTaskResponse] | None = None
    event_cursor: int | None = None


class WorkflowListResponse(BaseModel):
    items: list[WorkflowResponse]
    event_cursor: int


class SessionEventResponse(BaseModel):
    id: int
    source: str
    kind: str
    payload: dict[str, Any]
    created_at: str


class SessionArtifactResponse(BaseModel):
    path: str
    name: str
    kind: Literal["image", "table", "data", "document"]
    size: int
    updated_at: str


class SessionTreeEntryResponse(BaseModel):
    name: str
    path: str
    is_dir: bool


class DiffLineResponse(BaseModel):
    kind: Literal["added", "removed", "context"]
    text: str


class SessionDiffResponse(BaseModel):
    path: str
    binary: bool = False
    additions: int = 0
    deletions: int = 0
    lines: list[DiffLineResponse] = []


class ChangedPathResponse(BaseModel):
    path: str


class TableArtifactResponse(BaseModel):
    rows: list[list[str]]
    truncated: bool


class SettingsResponse(BaseModel):
    data_dir: str
    wandb_api_key_set: bool
    wandb_api_key_source: str | None = None


class RecordResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    markdown: str
    revision: int
    updated_at: str


def record_revision(records_dir: Path, record_id: str) -> int:
    return Vault(root=records_dir).file_path(record_id).stat().st_mtime_ns


def local_record_response(record: Record, records_dir: Path) -> dict[str, Any]:
    path = Vault(root=records_dir).file_path(record.id)
    stat = path.stat()
    return {
        **record.metadata,
        "id": record.id,
        "markdown": str(record.markdown),
        "revision": stat.st_mtime_ns,
        "updated_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
    }


def job_response(row: JobRow) -> dict[str, Any]:
    payload = row.payload
    return {
        "id": row.id,
        "record_id": row.record_id,
        "executor": row.executor,
        "command": payload.get("command", []),
        "state": row.state,
        "result": payload.get("result", {}),
        "updated_at": row.updated_at.isoformat(),
    }


def session_response(
    row: AgentSession,
    *,
    waiting_for_input: bool = False,
    is_generating: bool = False,
    event_cursor: int = 0,
    active_prompt_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "agent": row.agent,
        "title": row.title,
        "objective": row.objective,
        "status": row.status,
        "waiting_for_input": waiting_for_input,
        "is_generating": is_generating,
        "event_cursor": event_cursor,
        "active_prompt_ids": active_prompt_ids or [],
        "native_session_id": row.native_session_id,
        "worktree_path": row.worktree_path,
        "parent_session_id": row.parent_session_id,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def message_response(row: Message) -> dict[str, Any]:
    client_id = row.delivery_id
    if row.role == "assistant" and client_id and client_id.startswith("assistant:"):
        client_id = client_id.removeprefix("assistant:")
    return {
        "id": row.id,
        "role": row.role,
        "content": row.content,
        "client_id": client_id,
        "created_at": row.created_at.isoformat(),
    }
