"""Run one real OpenCode ACP turn against a registered Studio project."""

from __future__ import annotations

import argparse
import asyncio
from uuid import uuid4

from common import open_project_sessions
from sqlalchemy import select

from hiraku.persistence.database import SessionEvent


async def smoke(project_path, operation_id: str, timeout: float) -> None:
    engine, sessions, project_id = open_project_sessions(project_path)
    session = await sessions.create(
        project_id=project_id,
        agent="opencode",
        title="OpenCode ACP smoke check",
        idempotency_key=f"{operation_id}:session",
    )
    try:
        result = await sessions.ask(
            session_id=session.id,
            client_id=f"{operation_id}:turn",
            text="Reply with one short sentence confirming the prompt was received.",
            timeout=timeout,
        )
        if result.status != "completed":
            raise RuntimeError(f"OpenCode turn ended with {result.status}")
        with sessions.store.sessions() as db:
            kinds = set(
                db.scalars(
                    select(SessionEvent.kind).where(
                        SessionEvent.session_id == session.id
                    )
                )
            )
        if "session_config_options" not in kinds:
            raise RuntimeError("ACP native configuration discovery was not persisted")
        if "agent_message_chunk" not in kinds or "assistant_message" not in kinds:
            raise RuntimeError("OpenCode response did not stream and persist")
        print(f"Session: {result.session_id}")
        print(f"Turn: {result.client_id} ({result.status}, {result.stop_reason})")
        print(result.response)
    finally:
        try:
            status = (await sessions.inspect(session.id))["status"]
            if status in {"queued", "starting", "active"}:
                await sessions.cancel(session.id)
                async with asyncio.timeout(15):
                    while (await sessions.inspect(session.id))["status"] != "cancelled":
                        await asyncio.sleep(0.1)
        finally:
            engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", help="Registered project path")
    parser.add_argument("--operation-id", default=None)
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    asyncio.run(smoke(args.project, args.operation_id or uuid4().hex, args.timeout))


if __name__ == "__main__":
    main()
