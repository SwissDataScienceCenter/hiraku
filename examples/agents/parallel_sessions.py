"""Run independent research questions in separate ACP sessions concurrently."""

from __future__ import annotations

import argparse
import asyncio
from uuid import uuid4

from common import open_project_sessions

QUESTIONS = (
    "Inspect the project records and identify assumptions that could affect the "
    "latest experimental result. Cite the relevant record IDs.",
    "Inspect the project's tracking configuration and recent results. Identify "
    "one reproducibility concern and cite the evidence.",
    "Inspect the project's methods records and suggest one independent validation "
    "experiment. Cite the supporting records.",
)


async def run_parallel(project_path, agent: str, operation_id: str):
    engine, sessions, project_id = open_project_sessions(project_path)
    try:

        async def run_one(index: int, question: str):
            name = f"analysis-{index + 1}"
            session = await sessions.create(
                project_id=project_id,
                agent=agent,
                title=f"Parallel analysis {index + 1}",
                idempotency_key=f"{operation_id}:{name}",
            )
            turn = await sessions.ask(
                session_id=session.id,
                client_id=f"{operation_id}:{name}:turn",
                text=(
                    f"{question}\n\nRead the project's Hiraku records and tracking "
                    "data as needed. Do not modify project files."
                ),
                timeout=900,
            )
            if turn.status != "completed":
                raise RuntimeError(f"{name} ended with status {turn.status}")
            details = await sessions.inspect(session.id)
            return session.id, details["worktree_path"], turn.response

        results = await asyncio.gather(
            *(run_one(index, question) for index, question in enumerate(QUESTIONS))
        )
        for index, (session_id, worktree, response) in enumerate(results, start=1):
            print(f"Analysis {index} — session {session_id}")
            print(f"Isolated worktree: {worktree}")
            print(response)
            print()
        print(
            "Each session has separate ACP conversation state and a separate Git "
            "worktree. All sessions use the same project records, tracking data, "
            "and Studio database."
        )
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "project", help="Path to an existing project registered in Studio"
    )
    parser.add_argument(
        "--agent", default="opencode", help="ACP agent for each session"
    )
    parser.add_argument(
        "--operation-id",
        default=None,
        help="Stable idempotency namespace; defaults to a new UUID",
    )
    args = parser.parse_args()
    asyncio.run(
        run_parallel(args.project, args.agent, args.operation_id or str(uuid4()))
    )


if __name__ == "__main__":
    main()
