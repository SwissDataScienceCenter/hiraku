"""Multi-agent scientific research using LangGraph and Hiraku."""

import asyncio
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from hiraku.studio.workflow_context import WorkflowContext


class ResearchState(TypedDict, total=False):
    objective: str
    proposal: str
    review: str
    methodology: str
    refined: str


def build_graph(workflow: WorkflowContext):
    async def design(state: ResearchState):
        proposal = await workflow.ask(
            "designer",
            f"""
            You are a scientific hypothesis designer.

            Research objective:
            {state["objective"]}

            Inspect existing project records, experiments, source code and evidence.
            Propose a novel, falsifiable hypothesis and a reproducible experiment.
            Do not modify files or submit jobs.
            """,
            step_id="design",
        )
        return {"proposal": proposal}

    async def review(state: ResearchState):
        response = await workflow.ask(
            "reviewer",
            f"""
            You are an independent scientific reviewer. Critically evaluate:

            {state["proposal"]}

            Assess novelty, validity, assumptions, and potential confounders.
            Do not modify files or submit jobs.
            """,
            step_id="review",
        )
        return {"review": response}

    async def methodology(state: ResearchState):
        response = await workflow.ask(
            "methodologist",
            f"""
            You are an experimental methodologist. Evaluate:

            {state["proposal"]}

            Assess experimental design, baselines, metrics, reproducibility,
            and feasibility. Do not modify files or submit jobs.
            """,
            step_id="methodology",
        )
        return {"methodology": response}

    async def refine(state: ResearchState):
        response = await workflow.ask(
            "designer",
            f"""
            Refine your original proposal using these independent evaluations.

            Scientific review:
            {state["review"]}

            Methodological review:
            {state["methodology"]}

            Return a final proposal containing hypothesis, motivation,
            experimental design, baselines, metrics, success criteria, and
            limitations. Do not execute the experiment.
            """,
            step_id="refine",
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
    builder.add_edge(["review", "methodology"], "refine")
    builder.add_edge("refine", END)
    return workflow.compile(builder)


async def main() -> None:
    objective = input("Research objective: ").strip()
    if not objective:
        raise ValueError("Research objective cannot be blank")

    async with WorkflowContext(
        Path.cwd(),
        name="Hypothesis refinement",
        objective=objective,
    ) as workflow:
        workflow.define_agent("designer", agent="codex", title="Designer")
        workflow.define_agent("reviewer", agent="codex", title="Reviewer")
        workflow.define_agent("methodologist", agent="codex", title="Methodologist")
        graph = build_graph(workflow)
        async for event in workflow.stream(graph, {"objective": objective}):
            print(event, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
