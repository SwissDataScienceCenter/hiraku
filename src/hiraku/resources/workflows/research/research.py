"""Parallel hypothesis exploration with combined research/coding agents."""

import asyncio
import json
import operator
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send, interrupt
from pydantic import BaseModel, ConfigDict, Field, model_validator

from hiraku.job import (
    Submission,
    observe_submission,
    prepare_job,
    submit_job,
)
from hiraku.project import Project
from hiraku.record import RecordUpdate
from hiraku.tracking.leaderboard import Leaderboard

load_dotenv()

ROOT = Path(os.getenv("HIRAKU_PROJECT_ROOT", ".")).resolve()


def create_model(thinking: bool):
    return ChatOpenAI(
        model=os.environ["OPENAI_MODEL"],
        base_url=os.environ["OPENAI_BASE_URL"],
        api_key=os.environ["OPENAI_API_KEY"],
        use_responses_api=False,
        timeout=180,
        extra_body={
            "chat_template_kwargs": {
                "enable_thinking": bool(thinking),
            },
            "thinking": {"type": "enabled" if thinking else "disabled"},
        },
    )


model = create_model(thinking=False)
thinking_model = create_model(thinking=True)


# Structured experiment design


class Experiment(BaseModel):
    hypothesis: str
    motivation: str
    implementation: str
    script: str = Field(description="Relative path of the Python entrypoint")
    args: list[str] = Field(default_factory=list)
    feedback_response: str = Field(
        default="",
        description="Explain which guidance IDs were incorporated or why not.",
    )


class CampaignProposal(BaseModel):
    objective: str
    hypotheses: list[str]
    rationale: str
    methodology: str
    evaluation: str
    limitations: str
    revision_summary: str


class Approval(BaseModel):
    decision: Literal["approve", "revise", "reject"]
    feedback: str | None = None

    @model_validator(mode="after")
    def require_feedback_for_revision(self):
        if self.decision == "revise" and not (self.feedback or "").strip():
            raise ValueError("Feedback is required when requesting a revision")
        return self


proposal_reviser = model.with_structured_output(
    CampaignProposal,
    method="function_calling",
)


# Campaign state


class CampaignInput(BaseModel):
    """Public input contract for the Agent Server graph."""

    model_config = ConfigDict(extra="forbid", strict=True)

    parent_record_id: str = Field(
        min_length=1,
        description="Hiraku record ID providing context and receiving the synthesis.",
    )
    objective: str = Field(
        min_length=1,
        description="Research question for the campaign.",
    )
    budget: int = Field(
        default=1,
        ge=1,
        le=10,
        description="Experiments per hypothesis, from 1 to 10.",
    )


@dataclass
class State:
    parent_record_id: str
    objective: str
    hypotheses: list[str] = field(default_factory=list)
    budget: int = 1
    proposal: dict = field(default_factory=dict)
    approved: bool = False
    approval_decision: Literal["approve", "revise", "reject"] | None = None
    approval_feedback: str | None = None
    campaign_id: str | None = None
    base_commit: str | None = None
    findings: Annotated[list[dict], operator.add] = field(default_factory=list)
    synthesis: str | None = None


# Independent researcher state


@dataclass
class WorkerState:
    parent_record_id: str
    objective: str
    hypothesis: str
    campaign_id: str
    worker_id: str
    base_commit: str
    budget: int = 1
    workspace: str | None = None
    branch: str | None = None
    commit: str | None = None
    iteration: int = 0
    evidence: str = ""
    methodology: str = ""
    evaluation: str = ""
    guidance: list[dict] = field(default_factory=list)
    experiment: dict | None = None
    record_id: str | None = None
    job_id: str | None = None
    runs: list[dict] = field(default_factory=list)
    job_status: str | None = None
    findings: list[dict] = field(default_factory=list)


def project():
    return Project.discover(ROOT)


def slugify(value: str, *, max_length: int = 32) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:max_length].strip("-") or "research"


def campaign_slug(parent_record_id: str) -> str:
    root = ROOT / ".hiraku" / "worktrees"
    base = slugify(parent_record_id.replace("/", "-"), max_length=48)
    candidate = base
    suffix = 2
    while (root / candidate).exists():
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


# Campaign nodes


def validate_campaign_input(state: State) -> dict[str, Any]:
    """Validate the request before planning or other campaign work begins."""
    CampaignInput.model_validate(
        {
            "parent_record_id": state.parent_record_id,
            "objective": state.objective,
            "budget": state.budget,
        }
    )
    return {}


def approve(state: State):
    budget = state.budget

    decision = interrupt(
        {
            "question": "Approve research campaign, request a revision, or reject it?",
            "objective": state.objective,
            "hypotheses": state.hypotheses,
            "experiments_per_agent": budget,
            "proposal": state.proposal,
        },
        response_schema=Approval,
    )

    approval = Approval.model_validate(decision)

    return {
        "approved": approval.decision == "approve",
        "approval_decision": approval.decision,
        "approval_feedback": approval.feedback,
        "campaign_id": campaign_slug(state.parent_record_id),
        "base_commit": git(ROOT, "rev-parse", "HEAD"),
        "budget": budget,
    }


def dispatch(state: State):
    if state.approval_decision == "revise":
        return "plan"

    if not state.approved or not state.hypotheses:
        return END

    hypotheses = state.hypotheses
    worker_ids = []
    seen: dict[str, int] = {}
    for hypothesis in hypotheses:
        slug = slugify(hypothesis)
        seen[slug] = seen.get(slug, 0) + 1
        if seen[slug] > 1:
            slug = f"{slug}-{seen[slug]}"
        worker_ids.append(slug)

    return [
        Send(
            "research",
            {
                "parent_record_id": state.parent_record_id,
                "objective": state.objective,
                "hypothesis": hypothesis,
                "campaign_id": state.campaign_id,
                "worker_id": worker_id,
                "base_commit": state.base_commit,
                "budget": state.budget,
                "methodology": state.proposal.get("methodology", ""),
                "evaluation": state.proposal.get("evaluation", ""),
                "iteration": 0,
                "findings": [],
            },
        )
        for hypothesis, worker_id in zip(hypotheses, worker_ids, strict=True)
    ]


async def plan(state: State):
    parent = project().vault.load(state.parent_record_id)
    feedback = state.approval_feedback
    feedback_text = feedback or "No reviewer feedback yet. Create the initial plan."

    proposal = await proposal_reviser.ainvoke(
        [
            (
                "system",
                "Create or revise the research campaign proposal. When reviewer "
                "feedback is provided, address it directly. Keep the objective "
                "and hypotheses scientifically testable. Preserve the number of "
                "hypotheses in the current proposal unless reviewer feedback "
                "explicitly requests a different number. Return an objective and "
                "hypothesis list, rationale, methodology, evaluation, limitations and "
                "revision summary for approval; do not start research. "
                "Preserve the baseline evaluation and flag changes with conflicts.",
            ),
            (
                "human",
                f"Project context: {str(parent.markdown)[:12000]}\n"
                f"Current objective: {state.objective}\n"
                f"Current hypotheses: {json.dumps(state.hypotheses)}\n"
                f"Previous proposal: {json.dumps(state.proposal)}\n"
                f"Reviewer feedback: {feedback_text}\n"
                f"Experiments per agent: {state.budget}",
            ),
        ]
    )

    get_stream_writer()({"type": "proposal", "proposal": proposal.model_dump()})
    return {
        "proposal": proposal.model_dump(),
        "objective": proposal.objective,
        "hypotheses": proposal.hypotheses,
        "approved": False,
    }


# Researcher nodes


async def observe(state: WorkerState, runtime: Runtime, config: RunnableConfig):
    p = project()

    parent = p.vault.load(state.parent_record_id)
    records = p.vault.descendants(parent.id)

    evidence = "\n\n".join(
        f"Record: {record.id}\n{str(record.markdown)[:3000]}"
        for record in [parent, *records[-20:]]
    )

    guidance = []
    thread_id = config.get("configurable", {}).get("thread_id")
    if runtime.store is not None and thread_id:
        namespace = ("research", thread_id, "feedback")
        offset = 0
        while True:
            items = await runtime.store.asearch(namespace, limit=100, offset=offset)
            for item in items:
                if item.value.get("target") in {"*", state.worker_id}:
                    guidance.append(
                        {
                            "id": item.key,
                            "message": item.value["message"],
                            "created_at": str(item.created_at),
                        }
                    )
            if len(items) < 100:
                break
            offset += len(items)
        guidance.sort(key=lambda item: (item["created_at"], item["id"]))
    get_stream_writer()(
        {
            "type": "observation",
            "worker_id": state.worker_id,
            "iteration": state.iteration + 1,
            "feedback_available": [item["id"] for item in guidance],
        }
    )
    return {"evidence": evidence, "guidance": guidance}


def git(directory: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=directory,
        text=True,
    ).strip()


def initialize_workspace(state: WorkerState):
    if Path(git(ROOT, "rev-parse", "--show-toplevel")) != ROOT:
        raise ValueError("For this demo, Hiraku root must be the Git repository root")

    worker_id = state.worker_id
    campaign_id = state.campaign_id
    branch = f"research/{campaign_id}/{worker_id}"
    workspace = ROOT / ".hiraku" / "worktrees" / campaign_id / worker_id
    workspace.parent.mkdir(parents=True, exist_ok=True)

    if not workspace.exists():
        git(ROOT, "worktree", "add", "-b", branch, str(workspace), state.base_commit)

    if git(workspace, "branch", "--show-current") != branch:
        raise RuntimeError(f"Unexpected branch in {workspace}")

    print(f"[{worker_id}] Workspace: {workspace}", flush=True)
    return {"workspace": str(workspace), "branch": branch}


def source_path(workspace: Path, name: str, *, write: bool = False) -> Path:
    """Limit agent tools to Python sources inside the worktree."""
    rel = Path(name)
    if rel.is_absolute() or any(part.startswith(".") for part in rel.parts):
        raise ValueError("Use a relative, non-hidden Python source path")
    path = (workspace / rel).resolve()
    if not path.is_relative_to(workspace) or path.suffix != ".py":
        raise ValueError("Path must be a Python source inside the worktree")
    if write and not (rel == Path("train.py") or rel.parts[0] == "experiments"):
        raise ValueError("Only train.py and experiments/*.py may be edited")
    return path


def make_agent(workspace: Path):
    @tool
    def list_sources() -> list[str]:
        """List Python source files in the repository, excluding hidden directories."""
        names = git(workspace, "ls-files", "--cached", "--others", "--exclude-standard")
        return sorted(
            {
                name
                for name in names.splitlines()
                if name.endswith(".py")
                and not any(part.startswith(".") for part in Path(name).parts)
            }
        )[:100]

    @tool
    def read_source(path: str) -> str:
        """Read a Python source file in your research workspace."""
        try:
            return source_path(workspace, path).read_text(encoding="utf-8")[:40000]
        except (OSError, ValueError) as exc:
            return f"ERROR: {exc}"

    @tool
    def write_source(path: str, content: str) -> str:
        """Create or replace train.py or a Python script under experiments/."""
        try:
            target = source_path(workspace, path, write=True)
            compile(content, str(target), "exec")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            return f"Saved {path}; syntax check passed"
        except (OSError, ValueError, SyntaxError) as exc:
            return f"ERROR: {exc}"

    return create_agent(
        model=model,
        tools=[list_sources, read_source, write_source],
        response_format=ToolStrategy(Experiment),
        middleware=[ModelCallLimitMiddleware(run_limit=16, exit_behavior="end")],
        system_prompt=(
            "You are an autonomous computational researcher and Python programmer. "
            "Design AND implement one experiment for your assigned hypothesis. "
            "Read train.py first, data split, metrics and tracking. "
            "Read the shared evidence and prior results before deciding what to try. "
            "Use existing dependencies only. You may edit train.py or create Python "
            "scripts under experiments/. Preserve the dataset, split, random seed, "
            "evaluation protocol and MLflow attribution. "
            "Use the same metric names and MLflow experiment as the baseline. "
            "Run CPU-only experiments. Do not fabricate results, submit jobs, "
            "install packages or modify evaluation to improve the score. "
            "Return the scientific rationale, implementation description, relative "
            "Python entrypoint and its arguments. The workflow executes it for you. "
            "Stop after implementing ONE experiment."
        ),
        debug=os.getenv("DEBUG", "0") == "1",
    )


async def investigate(state: WorkerState):
    workspace = Path(state.workspace)
    get_stream_writer()(
        {
            "type": "progress",
            "worker_id": state.worker_id,
            "phase": "investigate",
            "iteration": state.iteration + 1,
        }
    )
    agent = make_agent(workspace)
    result = await agent.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"Objective: {state.objective}\n"
                        f"Assigned hypothesis: {state.hypothesis}\n"
                        f"Iteration: {state.iteration + 1}/{state.budget}\n\n"
                        f"Approved methodology: {state.methodology}\n"
                        f"Approved evaluation: {state.evaluation}\n"
                        f"Human guidance: {json.dumps(state.guidance)}\n"
                        "Explain how you addressed each in feedback_response.\n"
                        f"Shared evidence:\n{state.evidence}\n\n"
                        f"Own previous results:\n{json.dumps(state.findings)[-16000:]}"
                    ),
                }
            ]
        },
        config={"recursion_limit": 100},
    )
    if not result.get("structured_response"):
        raise RuntimeError("Research agent ended without an executable experiment")
    experiment = Experiment.model_validate(result["structured_response"])
    entrypoint = source_path(workspace, experiment.script, write=True)
    if not entrypoint.is_file():
        raise ValueError(f"Missing experiment script: {experiment.script}")
    compile(entrypoint.read_text(encoding="utf-8"), str(entrypoint), "exec")
    get_stream_writer()(
        {
            "type": "experiment_proposed",
            "worker_id": state.worker_id,
            "experiment": experiment.model_dump(),
        }
    )
    return {"experiment": experiment.model_dump()}


def commit_implementation(state: WorkerState):
    workspace = Path(state.workspace)
    # Stage only approved Python implementation files, including new scripts.
    paths = ["train.py"]
    experiments = workspace / "experiments"
    if experiments.exists():
        paths.extend(
            str(p.relative_to(workspace))
            for p in experiments.rglob("*.py")
            if p.is_file()
        )
    for path in paths:
        if (workspace / path).is_file():
            source_path(workspace, path, write=True)
            git(workspace, "add", "--", path)

    changed = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=workspace)
    if changed.returncode == 1:
        git(workspace, "commit", "-m", f"Research experiment {state.iteration + 1}")
    elif changed.returncode != 0:
        changed.check_returncode()
    if git(workspace, "status", "--porcelain", "--untracked-files=all"):
        raise RuntimeError("Unexpected uncommitted files in research workspace")
    return {"commit": git(workspace, "rev-parse", "HEAD")}


def submit(state: WorkerState):
    p = project()
    exp = state.experiment

    record_id = (
        f"{state.parent_record_id}/"
        f"{state.campaign_id}/"
        f"{state.worker_id}/"
        f"experiment-{state.iteration + 1:03d}"
    )

    markdown = (
        f"## Hypothesis\n\n{exp['hypothesis']}\n\n"
        f"## Motivation\n\n{exp['motivation']}\n\n"
        f"## Implementation\n\n{exp['implementation']}\n\n"
        f"## Human guidance response\n\n{exp.get('feedback_response', '')}\n\n"
    )

    if not p.vault.file_path(record_id).exists():
        p.vault.create(
            record_id,
            type="experiment",
            title=exp["hypothesis"],
            parent_id=state.parent_record_id,
            markdown=markdown,
            commit=state.commit,
            branch=state.branch,
        )

    # Reuse an existing recorded submission on replay.
    previous = Submission.list(p, record_id=record_id)

    if previous:
        return {
            "record_id": record_id,
            "job_id": previous[0].id,
        }

    workspace = Path(state.workspace)
    script = source_path(workspace, exp["script"], write=True)
    if git(workspace, "rev-parse", "HEAD") != state.commit:
        raise RuntimeError("Workspace HEAD changed before submission")
    # Use the demo project's existing Python environment, not a new uv environment.
    # No arbitrary shell command is accepted from the model.
    command = [sys.executable, str(script), *exp["args"]]
    job = prepare_job(
        command,
        project=p,
        record_id=record_id,
        directory=workspace,
        env={
            key: os.environ[key]
            for key in ("MLFLOW_TRACKING_URI",)
            if key in os.environ
        },
    )

    submission = submit_job(
        job,
        project=p,
        executor="local-detached",
    )

    get_stream_writer()(
        {
            "type": "job_submitted",
            "worker_id": state.worker_id,
            "job_id": submission.id,
            "record_id": record_id,
        }
    )
    print(f"[{state.worker_id}] Submitted {submission.id}")

    return {
        "record_id": record_id,
        "job_id": submission.id,
    }


async def collect(state: WorkerState):
    p = project()

    # Poll in Python, not through an LLM.
    async with asyncio.timeout(600):
        while True:
            entry = Submission.load(p, state.job_id)

            result = await asyncio.to_thread(observe_submission, entry, p)

            status = result["status"]["state"].upper()

            if status in {"COMPLETED", "FAILED", "CANCELED"}:
                break

            await asyncio.sleep(2)

    runs = []

    if status == "COMPLETED":
        leaderboard = Leaderboard.load(p, "default")

        tracked = await asyncio.to_thread(
            leaderboard.list_runs,
            p,
            record_id=state.record_id,
        )

        runs = [run.model_dump(mode="json", fallback=dict) for run in tracked]

    return {
        "job_status": status,
        "runs": runs,
    }


async def analyze(state: WorkerState):
    p = project()

    response = await model.ainvoke(
        [
            (
                "system",
                "Evaluate the experiment scientifically. "
                "Explain what the actual evidence supports, "
                "whether the hypothesis remains plausible, "
                "and what experiment should follow. "
                "Do not invent missing results. "
                "Distinguish failure from negative evidence.",
            ),
            (
                "human",
                f"Hypothesis: {state.hypothesis}\n"
                f"Experiment: {state.experiment}\n"
                f"Job status: {state.job_status}\n"
                f"Tracked runs: {json.dumps(state.runs, indent=2)}\n"
                f"Previous findings: {state.findings}",
            ),
        ]
    )

    record = p.vault.load(state.record_id)

    markdown = (
        f"{record.markdown}\n\n"
        f"## Execution\n\n"
        f"Job: {state.job_id}\n\n"
        f"Status: {state.job_status}\n\n"
        f"Commit: {state.commit}\n\n"
        f"## Interpretation\n\n{response.text}\n"
    )

    p.vault.update(
        record,
        RecordUpdate(markdown=markdown),
    )

    finding = {
        "record_id": state.record_id,
        "worker_id": state.worker_id,
        "job_status": state.job_status,
        "runs": state.runs,
        "interpretation": response.text,
        "feedback_response": state.experiment.get("feedback_response", ""),
    }

    get_stream_writer()({"type": "scientific_finding", **finding})
    print(f"[{state.worker_id}] Experiment analyzed")

    return {
        "findings": [*state.findings, finding],
        "iteration": state.iteration + 1,
    }


def continue_research(state: WorkerState):
    if state.iteration >= state.budget:
        return END

    return "observe"


# Independent autonomous researcher graph


def build_researcher():
    return (
        StateGraph(WorkerState)
        .add_sequence(
            [
                initialize_workspace,
                observe,
                investigate,
                commit_implementation,
                submit,
                collect,
                analyze,
            ]
        )
        .add_edge(START, "initialize_workspace")
        .add_conditional_edges(
            "analyze",
            continue_research,
            ["observe", END],
        )
    )


researcher = build_researcher().compile()


async def research(state: WorkerState, config: RunnableConfig):
    result = await researcher.ainvoke(state, config={**config, "recursion_limit": 100})

    return {"findings": result["findings"]}


async def synthesize(state: State):
    response = await model.ainvoke(
        [
            (
                "system",
                "Write a final scientific synthesis of this research campaign. "
                "Compare the findings across hypotheses, distinguish evidence "
                "from speculation, report failed or incomplete experiments, and "
                "state limitations and the strongest supported conclusion. "
                "Do not invent results.",
            ),
            (
                "human",
                f"Objective: {state.objective}\n"
                f"Hypotheses: {json.dumps(state.hypotheses)}\n"
                f"Findings: {json.dumps(state.findings, indent=2)}",
            ),
        ]
    )

    p = project()
    record = p.vault.load(state.parent_record_id)
    heading = f"## Campaign synthesis: {state.campaign_id}"
    markdown = record.markdown or ""
    if heading in markdown:
        markdown = markdown.split(heading, maxsplit=1)[0].rstrip()
    markdown = f"{markdown}\n\n{heading}\n\n{response.text}\n"
    p.vault.update(record, RecordUpdate(markdown=markdown))

    return {"synthesis": response.text}


# Campaign graph


def build_graph():
    return (
        StateGraph(State, input_schema=CampaignInput)
        .add_node("validate_input", validate_campaign_input)
        .add_node("approve", approve)
        .add_node("research", research)
        .add_node("plan", plan)
        .add_node("synthesize", synthesize)
        .add_edge(START, "validate_input")
        .add_edge("validate_input", "plan")
        .add_edge("plan", "approve")
        .add_conditional_edges("approve", dispatch, ["plan", "research", END])
        .add_edge("research", "synthesize")
        .add_edge("synthesize", END)
    )


# Studio-compatible graph export
graph = build_graph().compile()
