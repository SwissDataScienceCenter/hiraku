"""Refine a scientific hypothesis through independent designer and reviewer sessions."""

from __future__ import annotations

import argparse
import asyncio
from uuid import uuid4

from common import open_project_sessions


async def refine(project_path, agent: str, reviewer_agent: str, operation_id: str):
    engine, sessions, project_id = open_project_sessions(project_path)
    try:
        designer = await sessions.create(
            project_id=project_id,
            agent=agent,
            title="Hypothesis designer",
            idempotency_key=f"{operation_id}:designer",
        )
        reviewer = await sessions.create(
            project_id=project_id,
            agent=reviewer_agent,
            title="Hypothesis reviewer",
            idempotency_key=f"{operation_id}:reviewer",
        )

        draft = await sessions.ask(
            session_id=designer.id,
            client_id=f"{operation_id}:draft",
            timeout=900,
            text=(
                "Inspect this Hiraku project's scientific records and recent "
                "experiment results. Propose one testable hypothesis grounded in "
                "that evidence. Cite record IDs and state a measurable outcome. "
                "Do not modify project files."
            ),
        )
        if draft.status != "completed":
            raise RuntimeError(f"Designer turn ended with status {draft.status}")

        review = await sessions.ask(
            session_id=reviewer.id,
            client_id=f"{operation_id}:review",
            timeout=900,
            text=(
                "Critically review this proposed scientific hypothesis. Check its "
                "connection to the evidence, falsifiability, confounders, and the "
                "smallest useful experiment. Return concrete objections and "
                "improvements. Do not modify project files.\n\n"
                f"Hypothesis draft:\n{draft.response}"
            ),
        )
        if review.status != "completed":
            raise RuntimeError(f"Reviewer turn ended with status {review.status}")

        final = await sessions.ask(
            session_id=designer.id,
            client_id=f"{operation_id}:refine",
            timeout=900,
            text=(
                "Refine your hypothesis in response to the critical review. Keep it "
                "testable, cite the supporting Hiraku record IDs, specify the "
                "independent and dependent variables, and describe a minimal "
                "reproducible experiment. Do not modify project files.\n\n"
                f"Draft:\n{draft.response}\n\nReview:\n{review.response}"
            ),
        )
        if final.status != "completed":
            raise RuntimeError(f"Final designer turn ended with status {final.status}")

        print(f"Designer session: {designer.id}")
        print(f"Reviewer session: {reviewer.id}")
        print("\nFinal hypothesis proposal\n")
        print(final.response)
        print(
            "\nBoth sessions are persisted in the Studio database and visible in "
            "Studio."
        )
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "project", help="Path to an existing project registered in Studio"
    )
    parser.add_argument("--agent", default="opencode", help="Designer ACP agent")
    parser.add_argument(
        "--reviewer-agent", default="opencode", help="Reviewer ACP agent"
    )
    parser.add_argument(
        "--operation-id",
        default=None,
        help="Stable idempotency namespace; defaults to a new UUID",
    )
    args = parser.parse_args()
    operation_id = args.operation_id or str(uuid4())
    asyncio.run(
        refine(
            args.project,
            args.agent,
            args.reviewer_agent,
            operation_id,
        )
    )


if __name__ == "__main__":
    main()
