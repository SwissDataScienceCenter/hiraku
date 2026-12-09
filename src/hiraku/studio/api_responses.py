"""Serialize Studio database rows and local Hiraku records for HTTP responses."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..record import Record, Vault
from .database import AgentSession, Chat, ChatMessage, JobRow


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
    payload = json.loads(row.payload_json)
    return {
        "id": row.id,
        "record_id": row.record_id,
        "submitted_by": row.submitted_by,
        "executor": row.executor,
        "command": payload.get("command", []),
        "state": row.state,
        "result": payload.get("result", {}),
        "updated_at": row.updated_at.isoformat(),
    }


def session_response(
    row: AgentSession, *, waiting_for_input: bool = False
) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "agent": row.agent,
        "status": row.status,
        "waiting_for_input": waiting_for_input,
        "native_session_id": row.native_session_id,
        "worktree_path": row.worktree_path,
        "parent_session_id": row.parent_session_id,
        "task": row.task,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def chat_response(
    row: Chat,
    sessions: list[AgentSession],
    native_subagent_count: int = 0,
    pending_permissions: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "objective": row.objective,
        "primary_session_id": row.primary_session_id,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "sessions": [
            session_response(
                session,
                waiting_for_input=bool(
                    pending_permissions and pending_permissions.get(session.id)
                ),
            )
            for session in sessions
        ],
        "native_subagent_count": native_subagent_count,
    }


def chat_message_response(row: ChatMessage) -> dict[str, Any]:
    return {
        "id": row.id,
        "role": row.role,
        "content": row.content,
        "session_id": row.session_id,
        "created_at": row.created_at.isoformat(),
    }
