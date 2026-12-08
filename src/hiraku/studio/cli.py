"""Commands for running and initializing the Studio control plane."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import click


@click.group()
def main() -> None:
    """Run the Hiraku Studio API."""


def _backfill_sessions(db: Any) -> None:
    from sqlalchemy import select

    from .database import AgentSession, Chat, ChatMessage, SessionEvent

    sessions = db.scalars(
        select(AgentSession).where(AgentSession.chat_id.is_(None))
    ).all()
    for session in sessions:
        chat_id = str(uuid4())
        events = db.scalars(
            select(SessionEvent)
            .where(SessionEvent.session_id == session.id)
            .order_by(SessionEvent.id)
        ).all()
        chat = Chat(
            id=chat_id,
            project_id=session.project_id,
            owner_id=session.owner_id,
            title=f"{session.agent.title()} research",
            objective="",
            primary_session_id=session.id,
            created_at=session.created_at,
            updated_at=session.updated_at,
        )
        db.add(chat)
        assistant_messages: dict[str, ChatMessage] = {}
        for event in events:
            payload = json.loads(event.payload_json)
            if event.source == "user" and event.kind == "prompt":
                content = payload.get("text", "")
                if content:
                    db.add(
                        ChatMessage(
                            id=str(uuid4()),
                            chat_id=chat_id,
                            role="user",
                            content=content,
                            session_id=session.id,
                            created_at=event.created_at,
                        )
                    )
                    if not chat.objective:
                        chat.objective = content
                        chat.title = (
                            content.splitlines()[0].strip()[:200] or "Research chat"
                        )
            elif event.source == "agent" and event.kind == "agent_message_chunk":
                message_id = payload.get("messageId") or str(uuid4())
                content_block = payload.get("content")
                content = (
                    content_block.get("text", "")
                    if isinstance(content_block, dict)
                    else ""
                )
                if content:
                    message = assistant_messages.get(message_id)
                    if message is None:
                        message = ChatMessage(
                            id=str(uuid4()),
                            chat_id=chat_id,
                            role="assistant",
                            content=content,
                            session_id=session.id,
                            created_at=event.created_at,
                        )
                        assistant_messages[message_id] = message
                        db.add(message)
                    else:
                        message.content += content
        session.chat_id = chat_id
        db.add(session)


@main.command("init-db")
def init_db() -> None:
    """Create or upgrade the PostgreSQL schema."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from .api import StudioSettings
    from .database import Base

    engine = create_engine(StudioSettings.from_env().database_url)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE studio_users ADD COLUMN IF NOT EXISTS "
                "password_hash VARCHAR(200)"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE studio_runners ADD COLUMN IF NOT EXISTS "
                "is_active BOOLEAN NOT NULL DEFAULT TRUE"
            )
        )
        for column, definition in (
            ("chat_id", "VARCHAR(36)"),
            ("parent_session_id", "VARCHAR(36)"),
            ("task", "TEXT"),
        ):
            connection.execute(
                text(
                    "ALTER TABLE studio_agent_sessions ADD COLUMN IF NOT EXISTS "
                    f"{column} {definition}"
                )
            )
    with Session(engine) as db:
        _backfill_sessions(db)
        db.commit()
    click.echo("Studio database initialized")


@main.command("serve")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8000, type=click.IntRange(1, 65535), show_default=True)
def serve(host: str, port: int) -> None:
    """Serve the control plane over HTTP."""
    if not os.environ.get("HIRAKU_STUDIO_SESSION_SECRET"):
        raise click.ClickException("HIRAKU_STUDIO_SESSION_SECRET must be configured")
    import uvicorn

    uvicorn.run("hiraku.studio.api:app", host=host, port=port)


@main.command("connect")
@click.option(
    "--project", "root", type=click.Path(path_type=Path, exists=True), required=True
)
@click.option("--api-url", required=True)
@click.option("--project-id", required=True)
@click.option(
    "--token",
    envvar="HIRAKU_STUDIO_RUNNER_TOKEN",
    prompt="Studio runner token",
    hide_input=True,
)
def connect_project(root: Path, api_url: str, project_id: str, token: str) -> None:
    """Import local records and configure a project to use shared Studio storage."""
    from ..project import Project
    from ..record import Vault
    from .remote import RemoteVault

    project = Project.discover(Path(root))
    local_records = Vault(root=project.records_dir).list()
    misspelled_records_dir = project.hiraku_dir / "recors"
    if misspelled_records_dir.is_dir():
        known_ids = {record.id for record in local_records}
        local_records.extend(
            record
            for record in Vault(root=misspelled_records_dir).list()
            if record.id not in known_ids
        )
    remote = RemoteVault(api_url, project_id, token)
    existing_ids = {record.id for record in remote.list()}
    imported = 0
    for record in local_records:
        if record.id not in existing_ids:
            remote.save(record)
            imported += 1
    project.studio_api_url = api_url
    project.studio_project_id = project_id
    project.storage_backend = "studio"
    project.save()
    click.echo(f"Connected {project.root} to Studio project {project_id}")
    skipped = len(local_records) - imported
    click.echo(
        f"Imported {imported} local records; skipped {skipped} already in Studio"
    )
