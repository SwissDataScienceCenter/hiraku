"""Multi-agent scientific research using LangGraph and Hiraku."""

import asyncio
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from hiraku.studio.agents.manager import AgentManager
from hiraku.studio.agents.runtime import AgentSessions
from hiraku.studio.database import ProjectRow, open_database
from hiraku.studio.workflows import Workflows, associate_current_task


class ResearchState(TypedDict, total=False):
    workflow_id: str
    objective: str

    designer_id: str
    reviewer_id: str
    methodologist_id: str

    proposal: str
    review: str
    methodology: str
    refined: str


def build_graph(
    sessions: AgentSessions,
    workflow_id: str,
    *,
    checkpointer: AsyncSqliteSaver | None = None,
):

    async def ask(
        state: ResearchState,
        role: str,
        session_id: str,
        turn_id: str,
        prompt: str,
    ) -> str:
        print(f"[{role}] Working...", flush=True)
        associate_current_task(session_id=session_id, turn_id=turn_id)

        result = await asyncio.wait_for(
            sessions.ask(
                session_id=session_id,
                text=prompt,
                client_id=turn_id,
            ),
            timeout=300,
        )

        if result.status != "completed":
            raise RuntimeError(f"{role} failed: {result.status}")

        print(f"\n[{role}] Completed")
        print(result.response)

        return result.response

    async def design(state: ResearchState):
        proposal = await ask(
            state,
            "design",
            state["designer_id"],
            f"{workflow_id}:turn:design",
            f"""
            You are a scientific hypothesis designer.

            Research objective:
            {state["objective"]}

            Inspect existing project records, experiments,
            source code and available evidence.

            Propose a novel, falsifiable hypothesis and
            a reproducible experiment to test it.

            Do not modify files or submit jobs.
            """,
        )

        return {"proposal": proposal}

    async def review(state: ResearchState):
        response = await ask(
            state,
            "review",
            state["reviewer_id"],
            f"{workflow_id}:turn:review",
            f"""
            You are an independent scientific reviewer.

            Critically evaluate the following proposal:

            {state["proposal"]}

            Assess novelty, validity, assumptions
            and potential confounders.

            Do not modify files or submit jobs.
            """,
        )

        return {"review": response}

    async def methodology(state: ResearchState):
        response = await ask(
            state,
            "methodology",
            state["methodologist_id"],
            f"{workflow_id}:turn:methodology",
            f"""
            You are an experimental methodologist.

            Evaluate the following proposal:

            {state["proposal"]}

            Assess experimental design, baselines,
            metrics, reproducibility and feasibility.

            Do not modify files or submit jobs.
            """,
        )

        return {"methodology": response}

    async def refine(state: ResearchState):
        response = await ask(
            state,
            "refine",
            state["designer_id"],
            f"{workflow_id}:turn:refine",
            f"""
            Refine your original proposal using these
            independent evaluations.

            Scientific review:
            {state["review"]}

            Methodological review:
            {state["methodology"]}

            Return a final proposal containing:
            - Hypothesis
            - Motivation
            - Experimental design
            - Baselines
            - Metrics
            - Success criteria
            - Limitations

            Do not execute the experiment.
            """,
        )

        return {"refined": response}

    builder = StateGraph(ResearchState)

    builder.add_node("design", design)
    builder.add_node("review", review)
    builder.add_node("methodology", methodology)
    builder.add_node("refine", refine)

    builder.add_edge(START, "design")

    builder.add_edge("design", "review")
    builder.add_edge("design", "methodology")

    builder.add_edge(
        ["review", "methodology"],
        "refine",
    )

    builder.add_edge("refine", END)

    return builder.compile(checkpointer=checkpointer)


async def main():
    engine = open_database()
    factory = sessionmaker(engine, expire_on_commit=False)

    manager = AgentManager(
        sessions=factory,
        database=Path(engine.url.database),
    )

    sessions = AgentSessions(manager)
    workflow_id = str(uuid4())

    try:
        with factory() as db:
            projects = db.scalars(select(ProjectRow)).all()

        if not projects:
            raise RuntimeError("No registered projects.")

        for i, project in enumerate(projects):
            print(f"[{i}] {project.name}")

        project = projects[int(input("Select project: "))]
        objective = input("Research objective: ").strip()

        async def create_agent(role: str):
            session = await sessions.create(
                project_id=project.id,
                agent="codex",
                title=role,
                idempotency_key=f"{workflow_id}:agent:{role.lower()}",
            )

            print(f"[{role}] Created: {session.id}")

            return session.id

        designer_id = await create_agent("Designer")
        reviewer_id = await create_agent("Reviewer")
        methodologist_id = await create_agent("Methodologist")

        initial_state: ResearchState = {
            "workflow_id": workflow_id,
            "objective": objective,
            "designer_id": designer_id,
            "reviewer_id": reviewer_id,
            "methodologist_id": methodologist_id,
        }

        project_root = Path(project.root_path)
        checkpoint_path = project_root / ".hiraku" / "workflow-checkpoints.sqlite"
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        async with AsyncSqliteSaver.from_conn_string(
            str(checkpoint_path)
        ) as checkpointer:
            graph = build_graph(sessions, workflow_id, checkpointer=checkpointer)
            workflows = Workflows(factory)
            final_state = initial_state
            async for event in workflows.stream(
                project_id=project.id,
                name="Hypothesis refinement",
                objective=objective,
                graph=graph,
                inputs=initial_state,
                workflow_id=workflow_id,
                config={"configurable": {"thread_id": workflow_id}},
            ):
                print(event, flush=True)
                if event.get("kind") == "workflow.update":
                    for update in event["payload"]["updates"].values():
                        if isinstance(update, dict):
                            final_state.update(update)

        print(final_state.get("refined", ""))

    finally:
        engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
