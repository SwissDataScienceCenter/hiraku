"""Checkpointed research workflow over Hiraku task and experiment records."""

from __future__ import annotations

import hashlib
import json
import math
import shlex
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, TypedDict

import frontmatter
import psij
from filelock import FileLock
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.config import get_config
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    Tag,
    TypeAdapter,
    model_validator,
)
from pydantic import ValidationError as PydanticValidationError

from hiraku import job as hiraku_job
from hiraku.errors import HirakuError, RecordNotFoundError, ValidationError
from hiraku.git import GitRepository
from hiraku.job import Submission, validate_command
from hiraku.markdown import Markdown
from hiraku.project import Project
from hiraku.record import Record
from hiraku.tracking import Run
from hiraku.tracking.leaderboard import Leaderboard
from hiraku.workflows import sessions
from hiraku.workflows.executors import (
    ChatExecutor,
    CliAgent,
    ExecutorError,
    agent_id,
    call_chat,
    run_cli,
    write_log,
)

Verdict = Literal["supports", "refutes", "inconclusive"]
ReviewStage = Literal["design", "code", "result", "acceptance"]
Affects = Literal["analysis", "runs", "code", "design", "setup", "task", "unknown"]
TriageDecision = Literal["follow-up", "stop"]
# Compute comes first, so jobs run while the agent analyzes and designs; reviews
# come right before the step they unblock.
WORK_PRIORITIES = (
    "launch",
    "review_code",
    "review_design",
    "meta_review",
    "fix",
    "implement",
    "review_result",
    "triage",
    "analyze",
    "design",
)
APPROVAL = (
    "Present this to the user and wait for their approval before you send the "
    "response; apply their changes first."
)
AUTONOMOUS = "Decide on your own; do not wait for the user."
GUIDANCE = (
    "Guidance from the person following this study; follow it where it applies "
    "to this step:\n"
)
RESEARCHER = (
    "Ask the researcher this question and wait for their answer. Do not answer "
    "for them, even when the study is autonomous."
)
REVIEW_CAPABILITIES = [
    "record.read",
    "filesystem.read",
    "web.search",
    "tracking.run.read",
]
FIX_CAPABILITIES = [
    "record.read",
    "filesystem.read",
    "filesystem.write",
    "shell.execute",
    "git.commit",
    "experiment.launch",
    "tracking.run.read",
]
# The reviews on by default: the design, the result and the study as a whole.
# The code is checked by the smoke test and by the result review that follows,
# so its own review is opt-in.
DEFAULT_REVIEWS: tuple[ReviewStage, ...] = ("design", "result", "acceptance")
# Keep the end of long smoke-test output.
SMOKE_OUTPUT_LIMIT = 4000
# Steps an executor may answer outside the harness. Their data holds what they
# need, so a model without tools can answer them; a code diff is inlined.
EXTERNAL_STEPS = (
    "review_design",
    "review_code",
    "review_result",
    "meta_review",
    "acceptance_review",
    "analyze",
    "triage",
    "summarize",
)
# Steps a headless coding agent may answer: it reads the code itself, and it
# may change it in `WRITE_STEPS`, each in the experiment's own worktree.
CLI_STEPS = (*EXTERNAL_STEPS, "design", "implement", "fix")
WRITE_STEPS = ("implement", "fix")
# Steps that wait for a person's approval unless the study is autonomous.
APPROVAL_STEPS = ("design", "triage")
# Keep an inlined diff within a model's context.
DIFF_LIMIT = 60000
# Seconds a wait for jobs blocks before it checks whether to pause.
WAIT_SLICE = 30.0
Sources = Annotated[
    list[str],
    Field(
        min_length=1,
        description="Where the judgement comes from: URLs, papers, or "
        "'model knowledge'.",
    ),
]


class ResearchState(TypedDict, total=False):
    arguments: dict[str, Any]
    run_id: str
    task: str
    leaderboard: str | None
    command: list[str]
    max_experiments: int
    max_depth: int
    max_repairs: int
    autonomous: bool
    reviews: list[str]
    review_rounds: int
    current: str
    acceptance_rounds: int
    # The commit under code review; a review must not change it.
    review_commit: str
    # Self-reported agent IDs and the role each one acted in.
    agents: dict[str, str]
    # Executors that answer steps outside the harness, by step.
    executors: dict[str, dict[str, Any]]
    # How Hiraku submits and waits for experiment jobs itself, if it does.
    jobs: dict[str, Any] | None
    # The one experiment an experiment session works on.
    experiment: str
    # How many experiment sessions a study session runs at a time, if it does.
    parallel: int
    poll: float
    step: str
    feedback: str
    final: str


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def _executor_kind(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("kind", "chat"))
    return str(getattr(value, "kind", "chat"))


Executor = Annotated[
    Annotated[ChatExecutor, Tag("chat")] | Annotated[CliAgent, Tag("cli")],
    Discriminator(_executor_kind),
]
EXECUTOR = TypeAdapter(Executor)


class JobRunner(_Strict):
    """How Hiraku launches experiments and waits for them, without the harness."""

    executor: str = Field(
        default="local-detached",
        min_length=1,
        description="PSI/J executor, e.g. `local-detached` or `slurm`.",
    )
    url: str | None = Field(default=None, description="Executor URL, if it needs one.")
    launcher: str | None = Field(default=None, description="PSI/J launcher name.")
    custom_attributes: dict[str, str] = Field(
        default_factory=dict,
        description="Executor-specific PSI/J attributes, e.g. `slurm.account`.",
    )
    wait_timeout: float | None = Field(
        default=None,
        gt=0,
        description="Seconds to wait for a job before checking the study again; "
        "omit to wait until a job ends.",
    )


class ResearchInput(_Strict):
    task: str | None = Field(
        default=None,
        min_length=1,
        description="Task record ID. Omit it to draft a new task with the user.",
    )
    leaderboard: str | None = Field(
        default=None,
        min_length=1,
        description="Leaderboard to read runs from; required when the project "
        "defines more than one.",
    )
    command: list[str] = Field(
        min_length=1, description="Command to run an experiment."
    )
    max_experiments: int = Field(default=6, gt=0, le=50)
    max_depth: int = Field(default=3, gt=0, le=10)
    max_repairs: int = Field(default=2, ge=0, le=5)
    autonomous: bool = Field(
        default=False,
        description="No person approves anything; the independent reviews in "
        "`reviews` take that role.",
    )
    reviews: list[ReviewStage] = Field(
        default_factory=lambda: list(DEFAULT_REVIEWS),
        description="The independent reviews that run when `autonomous` is set: "
        "`design`, `code`, `result`, and `acceptance` (the summary and the review "
        "of the whole study). Each costs a fresh session per use.",
    )
    review_rounds: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Fix rounds a review may send an experiment back for before "
        "a meta review rules on the open findings.",
    )
    acceptance_rounds: int = Field(
        default=1,
        ge=0,
        le=3,
        description="Times the acceptance review may reopen experiments.",
    )
    executors: dict[str, Executor] = Field(
        default_factory=dict,
        description="Steps answered outside the harness, by step name; the others "
        "go to the harness. `kind: chat` (the default) calls an OpenAI-compatible "
        f"chat endpoint, for {', '.join(EXTERNAL_STEPS)}. `kind: cli` runs a coding "
        "agent headless (Claude Code by default), also for design, implement and "
        "fix. A step whose executor fails is handed back to the harness.",
    )
    out_of_harness: CliAgent | None = Field(
        default=None,
        description="Run every step that can leave the harness with this coding "
        "agent, unless `executors` names another, and launch and wait for jobs "
        "with `jobs` (`local-detached` if omitted). Setup, drafting the task and "
        "the researcher's questions stay with the harness. Needs `autonomous`.",
    )

    jobs: JobRunner | None = Field(
        default=None,
        description="Let Hiraku launch each experiment as a job from a Git "
        "worktree of its commit and wait for it, instead of the harness. The "
        "command's tracking destination must not depend on the working directory.",
    )
    parallel: int | None = Field(
        default=None,
        gt=0,
        le=32,
        description="Run each experiment in its own session, at most this many at "
        "a time, each advanced by a background runner. This session only designs "
        "the first experiments, starts and watches the experiment sessions, and "
        "summarizes; start it detached (`hiraku workflow start --detach`). Steps "
        "without an executor wait for an answer in `hiraku workflow sessions`.",
    )
    experiment: str | None = Field(
        default=None,
        min_length=1,
        description="Work on this experiment of `task` only. A study with "
        "`parallel` starts these experiment sessions itself.",
    )
    poll: float = Field(
        default=10.0,
        gt=0,
        description="Seconds between checks of the experiment sessions.",
    )

    @model_validator(mode="after")
    def _check_executors(self) -> ResearchInput:
        if self.experiment and not self.task:
            raise ValueError("`experiment` needs `task`")
        if self.experiment and self.parallel:
            raise ValueError("An experiment session cannot run `parallel` sessions")
        for step, executor in self.executors.items():
            allowed = CLI_STEPS if isinstance(executor, CliAgent) else EXTERNAL_STEPS
            if step not in allowed:
                raise ValueError(
                    f"Step {step!r} cannot run outside the harness with a "
                    f"{executor.kind} executor"
                )
        if not self.autonomous:
            if self.out_of_harness:
                raise ValueError("`out_of_harness` needs `autonomous`")
            for step in APPROVAL_STEPS:
                if step in self.executors:
                    raise ValueError(
                        f"{step.title()} needs a person's approval unless autonomous"
                    )
        return self

    def resolved_executors(self) -> dict[str, ChatExecutor | CliAgent]:
        """Executors by step, with `out_of_harness` filling the unnamed steps."""
        executors: dict[str, ChatExecutor | CliAgent] = {}
        if self.out_of_harness:
            executors = {step: self.out_of_harness for step in CLI_STEPS}
        return {**executors, **self.executors}

    def resolved_jobs(self) -> JobRunner | None:
        if self.jobs is None and self.out_of_harness:
            return JobRunner()
        return self.jobs


def _agent() -> Any:
    return Field(
        default="",
        description="Your session or agent ID, if you have one. One ID cannot act "
        "in two roles of a study (author, a reviewer, meta reviewer).",
    )


class Plan(_Strict):
    record_id: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    hypothesis: str = Field(min_length=1)
    expected: str = Field(min_length=1)
    change: str = Field(min_length=1)


class Hypothesis(Plan):
    parent: str | None = Field(
        default=None,
        min_length=1,
        description="Experiment to build on; the task if omitted.",
    )


class DesignedResponse(_Strict):
    experiments: list[Plan] = Field(min_length=1)
    agent: str = _agent()


class CommitResponse(_Strict):
    commit: str = Field(min_length=1)
    smoke_command: str = Field(default="", description="The smoke test you ran.")
    smoke_output: str = Field(default="", description="Its output, or the end of it.")
    agent: str = _agent()


class Finding(_Strict):
    claim: str = Field(min_length=1, description="What is wrong.")
    evidence: str = Field(
        min_length=1, description="Why: run IDs with values, a diff line, a source."
    )
    severity: Literal["blocking", "minor"] = Field(
        default="blocking",
        description="Only blocking findings send the experiment back; minor ones "
        "are recorded as limitations.",
    )
    affects: Affects = Field(
        default="unknown",
        description="What the finding is about. `task` or `setup` is outside the "
        "experiment: the researcher decides.",
    )
    suggested_fix: str = ""
    unfixable: bool = Field(
        default=False,
        description="No fix to this experiment can resolve it, but it stays within "
        "the experiment's scope.",
    )
    continues: str = Field(
        default="",
        description="ID of an earlier finding that this one keeps open.",
    )


class Evidence(_Strict):
    run_id: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    value: float


class Judgement(_Strict):
    """A decision with findings; `fix` needs a blocking finding."""

    decision: Literal["approve", "fix"]
    findings: list[Finding] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Judgement:
        blocking = any(item.severity == "blocking" for item in self.findings)
        if self.decision == "fix" and not blocking:
            raise ValueError("`fix` needs at least one blocking finding")
        if self.decision == "approve" and blocking:
            raise ValueError("`approve` cannot come with a blocking finding")
        return self


class DesignVerdict(Judgement):
    record_id: str = Field(min_length=1)


class DesignReviewResponse(_Strict):
    verdicts: list[DesignVerdict] = Field(min_length=1)
    sources: Sources
    agent: str = _agent()


class CodeReviewResponse(Judgement):
    agent: str = _agent()


class ResultReviewResponse(Judgement):
    own_verdict: Verdict = Field(
        description="Your verdict from the runs, formed before reading the analysis."
    )
    sources: Sources
    evidence: list[Evidence] = Field(
        default_factory=list,
        description="The run values your findings rest on; each is checked against "
        "the data.",
    )
    agent: str = _agent()


class Ruling(_Strict):
    finding_id: str = Field(min_length=1)
    ruling: Literal["overrule", "limitation", "sustain"]
    reason: str = Field(min_length=1)


class MetaReviewResponse(_Strict):
    rulings: list[Ruling] = Field(min_length=1)
    sources: Sources
    evidence: list[Evidence] = Field(default_factory=list)
    agent: str = _agent()


class FindingResponse(_Strict):
    id: str = Field(min_length=1)
    action: Literal["done", "dispute", "limitation"] = Field(
        description="`done`: what changed. `dispute`: your argument and evidence. "
        "`limitation`: accepted and recorded."
    )
    note: str = Field(min_length=1)


class ExcludedRun(_Strict):
    run_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class FixResponse(_Strict):
    responses: list[FindingResponse] = Field(min_length=1)
    plan: Plan | None = Field(
        default=None, description="Design fix: the amended plan of this experiment."
    )
    commit: str = Field(default="", description="Code changed: the new commit.")
    smoke_command: str = ""
    smoke_output: str = ""
    verdict: Verdict | None = None
    conclusion: str | None = None
    excluded_runs: list[ExcludedRun] = Field(
        default_factory=list,
        description="Runs that are not valid evidence, each with a reason.",
    )
    agent: str = _agent()


class ResearcherResponse(_Strict):
    answer: Literal["resolved", "accept_risk", "conclude"]
    note: str = ""


class SummaryResponse(_Strict):
    report: str = Field(min_length=1)
    agent: str = _agent()


class Reopen(_Strict):
    record_id: str = Field(min_length=1)
    findings: list[Finding] = Field(min_length=1)


class AcceptanceResponse(_Strict):
    outcome: Literal["accept", "accept_with_caveats", "reopen"]
    caveats: list[str] = Field(default_factory=list)
    reopen: list[Reopen] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    sources: Sources
    agent: str = _agent()


class LaunchResponse(_Strict):
    event: Literal["launched", "failed"]
    record_id: str | None = None
    reason: str | None = None


class WaitResponse(_Strict):
    event: Literal["checked", "failed"]
    record_id: str | None = None
    reason: str | None = None


class AnalysisResponse(_Strict):
    verdict: Verdict
    conclusion: str = Field(min_length=1)
    agent: str = _agent()


class TriageResponse(_Strict):
    decision: TriageDecision
    reason: str = Field(min_length=1)


class SessionFailureResponse(_Strict):
    decision: Literal["retry", "fail"] = Field(
        description="`retry` starts a new session for the experiment from its "
        "records; `fail` records the experiment as failed."
    )
    reason: str = Field(
        default="", description="Why the experiment failed; needed for `fail`."
    )


class SetupResponse(_Strict):
    event: Literal["set_up"]


class DraftResponse(_Strict):
    record_id: str = Field(min_length=1)


def input_schema() -> dict[str, Any]:
    """Return the JSON Schema accepted when starting a research session."""
    return ResearchInput.model_json_schema()


def build_graph(checkpointer: BaseCheckpointSaver[Any], *, project: Project) -> Any:
    """Build the graph that guides setup, design, execution, and analysis."""
    path = Path(__file__).with_name("workflow.md")
    post = frontmatter.load(path)
    if post.metadata.get("id") != "research":
        raise ValueError("workflow.md must declare id: research")
    markdown = Markdown(post.content)

    def ask(
        state: ResearchState,
        title: str,
        data: dict[str, Any],
        response_model: type[BaseModel],
        capabilities: list[str],
        approval: str = "",
        role: str = "",
        workspace: Callable[[], Path] | None = None,
        check: Callable[[Any], str] | None = None,
    ) -> Any:
        """Answer a step: through its executor if it has one, else the harness.

        `workspace` gives a headless coding agent its working directory, and
        `check` vets its answer (an empty string when it holds).
        """
        instruction = markdown.section(f"## {title}")
        if title.startswith("Review "):
            rules = markdown.section("## Review rules").removeprefix("## Review rules")
            instruction += "\n\n" + rules.lstrip("\n")
        if approval:
            instruction = f"{instruction}\n\n{approval}"
        payload: dict[str, Any] = {
            "step": title.lower().replace(" ", "_"),
            "instruction": instruction,
            "data": data,
            "response_schema": response_model.model_json_schema(),
            "required_capabilities": capabilities,
        }
        if state.get("feedback"):
            payload["feedback"] = state["feedback"]
        guidance, given = sessions.guidance_for(project, _session(), payload["step"])
        if guidance:
            payload["guidance"] = guidance
            payload["instruction"] += (
                "\n\n" + GUIDANCE + "\n".join(f"- {text}" for text in guidance)
            )
        config = (state.get("executors") or {}).get(payload["step"])
        if config:
            parsed, handback = _execute(
                EXECUTOR.validate_python(config),
                payload,
                response_model,
                project,
                workspace=workspace,
                check=check,
            )
            if parsed is not None:
                for note in given:
                    _event(
                        project,
                        "guidance.applied",
                        step=payload["step"],
                        note=note["id"],
                    )
                return parsed
            payload = {**payload, "error": handback}
        # Guidance is for the agents: a step that a person or the harness answers
        # leaves it to the next one.
        sessions.release_guidance(project, _session(), [note["id"] for note in given])
        while True:
            response = interrupt(payload)
            try:
                parsed = response_model.model_validate(response)
            except PydanticValidationError as exc:
                error = f"Response does not match the schema: {exc}"
                payload = {**payload, "error": error}
                continue
            agent = getattr(parsed, "agent", "")
            clash = _role_clash(state.get("agents"), role, agent)
            if clash:
                payload = {**payload, "error": clash}
                continue
            return parsed

    def initialize(state: ResearchState) -> Command[Literal["select"]]:
        try:
            arguments = ResearchInput.model_validate(state.get("arguments", {}))
        except PydanticValidationError as exc:
            raise ValidationError(str(exc)) from exc
        task = arguments.task
        if task:
            try:
                record = project.vault.load(task)
            except HirakuError as exc:
                raise ValidationError(str(exc)) from exc
            if record.type != "task":
                raise ValidationError(f"Research root {task!r} must be a task record")
            task = record.id
        experiment = arguments.experiment or ""
        if experiment:
            try:
                record = project.vault.load(experiment)
            except HirakuError as exc:
                raise ValidationError(str(exc)) from exc
            if record.type != "experiment":
                raise ValidationError(f"{experiment!r} is not an experiment record")
            _record_depth(record, str(task), project)
            experiment = record.id
        return Command(
            update={
                "task": task or "",
                "leaderboard": arguments.leaderboard,
                "command": validate_command(arguments.command),
                "max_experiments": arguments.max_experiments,
                "max_depth": arguments.max_depth,
                "max_repairs": arguments.max_repairs,
                "autonomous": arguments.autonomous,
                "reviews": list(dict.fromkeys(arguments.reviews)),
                "review_rounds": arguments.review_rounds,
                "acceptance_rounds": arguments.acceptance_rounds,
                "agents": {},
                "executors": {
                    step: executor.model_dump()
                    for step, executor in arguments.resolved_executors().items()
                },
                "jobs": (
                    jobs.model_dump()
                    if (jobs := arguments.resolved_jobs()) is not None
                    else None
                ),
                "experiment": experiment,
                "parallel": arguments.parallel or 0,
                "poll": arguments.poll,
                "feedback": "",
            },
            goto="select",
        )

    def select(
        state: ResearchState,
    ) -> Command[
        Literal[
            "setup",
            "draft",
            "design",
            "review_design",
            "implement",
            "review_code",
            "launch",
            "wait",
            "analyze",
            "review_result",
            "fix",
            "meta_review",
            "researcher",
            "triage",
            "summarize",
            "accept",
            "dispatch",
            "done",
        ]
    ]:
        problems = _setup_problems(project, leaderboard=state.get("leaderboard"))
        if problems:
            return Command(update={"step": "setup"}, goto="setup")
        task_id = state.get("task") or ""
        if not task_id:
            return Command(update={"task": "", "step": "draft"}, goto="draft")

        _task(task_id, project)
        tree = _tree(state, project)
        # A study already past `max_experiments` is shown whole; it only gets
        # no new experiments.
        remaining = max(state["max_experiments"] - len(tree), 0)
        if state.get("experiment"):
            item = next(item for item in tree if item["id"] == state["experiment"])
            if not _has_work(item, remaining):
                return Command(update={"step": "done", "current": ""}, goto="done")
            step = "wait" if item["step"] == "waiting" else item["step"]
            update = {"step": step, "current": item["id"]}
            if step == "review_code":
                update["review_commit"] = project.vault.load(item["id"]).commit or ""
            return Command(update=update, goto=step)
        if state.get("parallel") and any(_has_work(item, remaining) for item in tree):
            return Command(update={"step": "dispatch", "current": ""}, goto="dispatch")
        candidates = [
            (WORK_PRIORITIES.index(item["step"]), index, item["id"])
            for index, item in enumerate(tree)
            if item["step"] in WORK_PRIORITIES
            and (item["step"] != "design" or remaining > 0)
        ]
        if not tree and remaining > 0:
            candidates.append((WORK_PRIORITIES.index("design"), -1, task_id))
        asking = [item["id"] for item in tree if item["step"] == "researcher"]
        if candidates:
            priority, _, current = min(candidates)
            step = WORK_PRIORITIES[priority]
            update: dict[str, Any] = {"step": step, "current": current}
            if step == "review_code":
                update["review_commit"] = project.vault.load(current).commit or ""
            return Command(update=update, goto=step)
        if asking:
            # Only experiments that can make no progress wait for the researcher;
            # every other experiment ran first.
            return Command(
                update={"step": "researcher", "current": asking[0]}, goto="researcher"
            )
        if any(item["step"] == "waiting" for item in tree):
            return Command(update={"step": "wait", "current": ""}, goto="wait")
        if tree and _review_on(state, "acceptance"):
            task = _task(task_id, project)
            if not getattr(task, "report", None):
                return Command(update={"step": "summarize"}, goto="summarize")
            if not getattr(task, "acceptance", None):
                return Command(update={"step": "accept"}, goto="accept")
        return Command(update={"step": "done", "current": ""}, goto="done")

    def setup(state: ResearchState) -> Command[Literal["setup", "select", "done"]]:
        data = {
            "problems": _setup_problems(project, leaderboard=state.get("leaderboard")),
            "slurm": shutil.which("sbatch") is not None,
            "job_scripts": _job_scripts(project.root),
            "leaderboards": Leaderboard.list(project),
        }
        ask(
            state,
            "Setup",
            data,
            SetupResponse,
            ["filesystem.read", "filesystem.write", "workflow.user_input"],
            approval=_approval(state),
        )
        problems = _setup_problems(project, leaderboard=state.get("leaderboard"))
        if problems:
            return Command(
                update={"feedback": "Still to fix: " + "; ".join(problems)},
                goto="setup",
            )
        return Command(update={"feedback": ""}, goto="select")

    def draft(state: ResearchState) -> Command[Literal["draft", "select"]]:
        data = {"command": state["command"]}
        response = ask(
            state,
            "Draft",
            data,
            DraftResponse,
            ["record.read", "record.create", "workflow.user_input"],
        )
        try:
            task = _task(response.record_id, project)
        except HirakuError as exc:
            return Command(update={"feedback": str(exc)}, goto="draft")
        return Command(update={"task": task.id, "feedback": ""}, goto="select")

    def design(state: ResearchState) -> Command[Literal["design", "select"]]:
        parent = project.vault.load(state["current"])
        tree = _tree(state, project)
        remaining = max(state["max_experiments"] - len(tree), 0)
        depth = _record_depth(parent, state["task"], project)
        data = {
            "task": state["task"],
            "parent": _describe(parent),
            "depth": depth + 1,
            "remaining": remaining,
            "tree": tree,
        }
        base = parent.commit if parent.type == "experiment" else None

        def design_workspace() -> Path:
            # Read-only: the code the new experiments will start from.
            commit = base or _head(project)
            return _worktree(project, f"design-{parent.id}", commit)

        response = ask(
            state,
            "Design",
            data,
            DesignedResponse,
            ["record.read", "record.create", "workflow.user_input"],
            approval=_approval(state),
            role="author",
            workspace=design_workspace,
        )

        def retry(message: str) -> Command[Literal["design", "select"]]:
            return _next("design", state, "author", response, feedback=message)

        if len(response.experiments) > remaining:
            return retry(f"Propose at most {remaining} experiments.")
        if depth >= state["max_depth"]:
            return retry(f"The maximum depth is {state['max_depth']}.")
        known = {record.id for record in project.vault.list()}
        identifiers = [plan.record_id for plan in response.experiments]
        if len(set(identifiers)) != len(identifiers) or known.intersection(identifiers):
            return retry("Experiment record IDs must be new and distinct.")
        sequence = max((int(item["sequence"]) for item in tree), default=0)
        try:
            for index, plan in enumerate(response.experiments, start=1):
                _create_experiment(
                    project, plan, parent.id, sequence + index, _reviews(state)
                )
                _event(
                    project,
                    "experiment.designed",
                    experiment=plan.record_id,
                    parent=parent.id,
                    summary=plan.summary,
                    hypothesis=_short(plan.hypothesis),
                )
        except HirakuError as exc:
            return retry(str(exc))
        return _next("select", state, "author", response, feedback="")

    def implement(state: ResearchState) -> Command[Literal["implement", "select"]]:
        experiment = project.vault.load(state["current"])
        data = {
            "task": state["task"],
            "experiment": _describe(experiment),
            "parent_commit": _parent_commit(experiment, project),
            "command": state["command"],
            "failure": getattr(experiment, "failure", None),
            "smoke_test_required": _autonomous(state),
            "project_setup": _project_setup(project),
        }
        work: dict[str, Any] = {}

        def implement_workspace() -> Path:
            work["base"] = _parent_commit(experiment, project) or _head(project)
            work["path"] = _work_tree(project, experiment.id, work["base"])
            return work["path"]

        response = ask(
            state,
            "Implement",
            data,
            CommitResponse,
            ["filesystem.read", "filesystem.write", "shell.execute", "git.commit"],
            role="author",
            workspace=implement_workspace,
            check=lambda reply: _check_commit(work["path"], reply.commit, work["base"]),
        )

        def retry(message: str) -> Command[Literal["implement", "select"]]:
            return _next("implement", state, "author", response, feedback=message)

        if _autonomous(state) and not (
            response.smoke_command.strip() and response.smoke_output.strip()
        ):
            return retry(
                "Run a smoke test of the change and send its command and output."
            )
        try:
            sha = GitRepository(project.root).resolve(response.commit)
        except HirakuError as exc:
            return retry(str(exc))
        experiment.failure = None
        _set_commit(experiment, sha, response)
        project.vault.save(experiment, overwrite=True)
        _event(project, "experiment.implemented", experiment=experiment.id, commit=sha)
        return _next("select", state, "author", response, feedback="")

    def launch(state: ResearchState) -> Command[Literal["launch", "select"]]:
        experiment = project.vault.load(state["current"])
        if state.get("jobs"):
            runner = JobRunner.model_validate(state["jobs"])
            error, job = _submit(experiment, state["command"], runner, project)
            if error:
                _failed(experiment.id, error, state, project)
            else:
                experiment.state = "launched"
                project.vault.save(experiment, overwrite=True)
                _event(
                    project,
                    "job.submitted",
                    experiment=experiment.id,
                    job=job,
                    executor=runner.executor,
                )
            return Command(update={"feedback": ""}, goto="select")
        command = state["command"]
        rendered = shlex.join(
            ["hiraku", "run", "--record", experiment.id, "--", *command]
        )
        response = ask(
            state,
            "Launch",
            {
                "experiment": _describe(experiment),
                "command": rendered,
                "project_setup": _project_setup(project),
            },
            LaunchResponse,
            ["experiment.launch", "tracking.run.read"],
        )
        if response.event == "failed":
            if response.record_id not in (None, experiment.id) or not response.reason:
                return Command(
                    update={
                        "feedback": "Report this experiment ID and the failure reason."
                    },
                    goto="launch",
                )
            _failed(experiment.id, response.reason, state, project)
            return Command(update={"feedback": ""}, goto="select")
        experiment.state = "launched"
        project.vault.save(experiment, overwrite=True)
        _event(project, "experiment.launched", experiment=experiment.id)
        return Command(update={"feedback": ""}, goto="select")

    def wait(state: ResearchState) -> Command[Literal["wait", "select"]]:
        def left_out(tree: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
            return {
                item["id"]: runs
                for item in tree
                if item["step"] == "waiting"
                and (
                    runs := _left_out_runs(
                        project.vault.load(item["id"]),
                        project,
                        leaderboard=state.get("leaderboard"),
                    )
                )
            }

        waiting = [
            item
            for item in _scoped(state, _tree(state, project))
            if item["step"] == "waiting"
        ]
        if state.get("jobs"):
            runner = JobRunner.model_validate(state["jobs"])
            submissions = {
                item["id"]: Submission.list(project, record_id=item["id"])
                for item in waiting
            }
            # An experiment whose jobs have all ended without a run with metrics
            # failed to run; the others wait for their jobs.
            ended = [
                item["id"]
                for item in waiting
                if all(entry.status.final for entry in submissions[item["id"]])
            ]
            if ended:
                stray = left_out(waiting)
                for record_id in ended:
                    _failed(
                        record_id,
                        _no_run(submissions[record_id], stray.get(record_id, [])),
                        state,
                        project,
                    )
                return Command(update={"feedback": ""}, goto="select")
            pending = [
                entry
                for entries in submissions.values()
                for entry in entries
                if not entry.status.final
            ]
            # Wait in slices, so a pause takes effect while jobs run.
            deadline = (
                None
                if runner.wait_timeout is None
                else time.monotonic() + runner.wait_timeout
            )
            while not sessions.pause_requested(project, _session()):
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    break
                if hiraku_job.wait_for_submissions(
                    pending,
                    project=project,
                    any_final=True,
                    timeout=timedelta(seconds=min(WAIT_SLICE, left or WAIT_SLICE)),
                ):
                    break
            for entry in pending:
                if entry.status.final:
                    _event(
                        project,
                        "job.finished",
                        experiment=entry.record_id,
                        job=entry.id,
                        state=str(entry.status.state),
                    )
            return Command(update={"feedback": ""}, goto="select")
        response = ask(
            state,
            "Wait",
            {
                "launched": waiting,
                "jobs": {item["id"]: _jobs(item["id"], project) for item in waiting},
                "runs_left_out": left_out(waiting),
                "project_setup": _project_setup(project),
            },
            WaitResponse,
            ["tracking.run.read", "workflow.user_input"],
        )
        if response.event == "failed":
            waiting_ids = {item["id"] for item in waiting}
            if response.record_id not in waiting_ids or not response.reason:
                return Command(
                    update={
                        "feedback": (
                            "Report a waiting experiment ID and the failure reason."
                        )
                    },
                    goto="wait",
                )
            _failed(response.record_id, response.reason, state, project)
            return Command(update={"feedback": ""}, goto="select")
        fresh = _scoped(state, _tree(state, project))
        if any(item["step"] == "waiting" for item in fresh) and not any(
            item["step"] in WORK_PRIORITIES for item in fresh
        ):
            stray = left_out(fresh)
            # A run of an earlier commit (for example before a review fix) is only
            # ignored; a run without one means the command does not record it.
            unrecorded = _runs_by_record(stray, recorded=False)
            earlier = _runs_by_record(stray, recorded=True)
            hint = ""
            if unrecorded:
                hint += (
                    " Runs with metrics but no commit were left out: "
                    + _list_runs(unrecorded)
                    + ". The command has to record the commit it runs at (for "
                    "W&B `hiraku.commit` in the run config); send `failed` for "
                    "the experiment so the code is fixed."
                )
            if earlier:
                hint += (
                    " Runs of an earlier commit were ignored: "
                    + _list_runs(earlier)
                    + "; wait for a run of the experiment's current commit."
                )
            return Command(
                update={
                    "feedback": (
                        "No launched experiment has a run with metrics yet; "
                        "wait for their jobs to end (`hiraku job wait`) before "
                        "you check again." + hint
                    )
                },
                goto="wait",
            )
        return Command(update={"feedback": ""}, goto="select")

    def analyze(state: ResearchState) -> Command[Literal["analyze", "select"]]:
        experiment = project.vault.load(state["current"])
        parent = project.vault.load(str(experiment.parent_id))
        task = _task(state["task"], project)
        runs = _matching_runs(experiment, project, leaderboard=state.get("leaderboard"))
        usable = [run for run in runs if run.metrics]
        data = {
            "experiment": _describe(experiment),
            "parent": _describe(parent) if parent.type == "experiment" else None,
            "metrics": _metrics(task),
            "runs": [
                {
                    "run_id": run.id,
                    "metrics": dict(run.metrics),
                    "params": dict(run.params),
                }
                for run in usable
            ],
        }
        response = ask(
            state,
            "Analyze",
            data,
            AnalysisResponse,
            ["record.read", "tracking.run.read", "workflow.user_input"],
            role="author",
        )
        if not usable:
            return _next(
                "analyze",
                state,
                "author",
                response,
                feedback="No attributed run with metrics is available yet.",
            )
        experiment.state = "analyzed"
        experiment.verdict = response.verdict
        experiment.conclusion = response.conclusion
        experiment.result_review = None
        project.vault.save(experiment, overwrite=True)
        _event(
            project,
            "experiment.analyzed",
            experiment=experiment.id,
            verdict=response.verdict,
            conclusion=_short(response.conclusion),
        )
        return _next("select", state, "author", response, feedback="")

    def review_design(
        state: ResearchState,
    ) -> Command[Literal["review_design", "select"]]:
        batch = _batch(state, project)
        parent = project.vault.load(str(batch[0].parent_id))
        task = _task(state["task"], project)
        data = {
            "task": _describe(task),
            "metrics": _metrics(task),
            "parent": _describe(parent),
            "experiments": [_describe(item) for item in batch],
            "tree": _tree(state, project),
        }
        response = ask(
            state,
            "Review design",
            data,
            DesignReviewResponse,
            REVIEW_CAPABILITIES,
            role="design_review",
        )
        wanted = sorted(item.id for item in batch)
        given = sorted(item.record_id for item in response.verdicts)
        if given != wanted:
            return _next(
                "review_design",
                state,
                "design_review",
                response,
                feedback="Give exactly one verdict for each experiment: "
                + ", ".join(wanted),
            )
        for verdict in response.verdicts:
            experiment = project.vault.load(verdict.record_id)
            _review(
                experiment,
                "design",
                verdict,
                state["review_rounds"],
                {"sources": response.sources, "agent": response.agent},
                project,
            )
            project.vault.save(experiment, overwrite=True)
        return _next("select", state, "design_review", response, feedback="")

    def review_code(
        state: ResearchState,
    ) -> Command[Literal["review_code", "select"]]:
        experiment = project.vault.load(state["current"])
        data = {
            "experiment": _describe(experiment),
            "command": state["command"],
            "diff": _diff(experiment, project),
            "smoke_test": {
                "command": getattr(experiment, "smoke_command", None),
                "output": getattr(experiment, "smoke_output", None),
            },
        }
        response = ask(
            state,
            "Review code",
            data,
            CodeReviewResponse,
            [*REVIEW_CAPABILITIES, "shell.execute"],
            role="code_review",
            workspace=lambda: _experiment_tree(experiment, project),
        )
        experiment = project.vault.load(state["current"])
        if experiment.commit != state.get("review_commit"):
            return _next(
                "review_code",
                state,
                "code_review",
                response,
                feedback="The experiment's commit changed during the review; "
                "a review must not change code.",
            )
        _review(
            experiment,
            "code",
            response,
            state["review_rounds"],
            {"agent": response.agent},
            project,
        )
        project.vault.save(experiment, overwrite=True)
        return _next("select", state, "code_review", response, feedback="")

    def review_result(
        state: ResearchState,
    ) -> Command[Literal["review_result", "select"]]:
        experiment = project.vault.load(state["current"])
        parent = project.vault.load(str(experiment.parent_id))
        task = _task(state["task"], project)
        plan = _describe(experiment)
        analysis = {
            "verdict": plan.pop("verdict", None),
            "conclusion": plan.pop("conclusion", None),
        }
        evidence = _evidence(experiment, project, leaderboard=state.get("leaderboard"))
        data = {
            "experiment": plan,
            "parent": _describe(parent) if parent.type == "experiment" else None,
            "metrics": _metrics(task),
            **evidence,
            "analysis": analysis,
        }
        response = ask(
            state,
            "Review result",
            data,
            ResultReviewResponse,
            REVIEW_CAPABILITIES,
            role="result_review",
            workspace=lambda: _experiment_tree(experiment, project),
        )
        problem = _check_evidence(response.evidence, [evidence])
        if problem:
            return _next(
                "review_result", state, "result_review", response, feedback=problem
            )
        experiment = project.vault.load(state["current"])
        _review(
            experiment,
            "result",
            response,
            state["review_rounds"],
            {
                "own_verdict": response.own_verdict,
                "sources": response.sources,
                "evidence": [item.model_dump() for item in response.evidence],
                "agent": response.agent,
            },
            project,
        )
        project.vault.save(experiment, overwrite=True)
        return _next("select", state, "result_review", response, feedback="")

    def fix(state: ResearchState) -> Command[Literal["fix", "select"]]:
        experiment = project.vault.load(state["current"])
        fixing = dict(experiment.fixing)
        kind = str(fixing["kind"])
        if not fixing.get("snapshot"):
            # Taken once, before the question: a resumed node runs again from the
            # top, and by then the author's changes are in place.
            fixing["snapshot"] = _snapshot(
                experiment, project, leaderboard=state.get("leaderboard")
            )
            experiment.fixing = fixing
            project.vault.save(experiment, overwrite=True)
        snapshot = fixing["snapshot"]
        task = _task(state["task"], project)
        data: dict[str, Any] = {
            "kind": kind,
            "task": _describe(task),
            "metrics": _metrics(task),
            "experiment": _describe(experiment),
            "findings": fixing["findings"],
            "thread": _thread(experiment),
            "command": state["command"],
            "tree": _tree(state, project),
        }
        if kind in ("result", "acceptance"):
            data.update(
                _evidence(experiment, project, leaderboard=state.get("leaderboard"))
            )
        if kind == "code":
            data["diff"] = _diff(experiment, project)
        work: dict[str, Any] = {}

        def fix_workspace() -> Path:
            start = experiment.commit or _parent_commit(experiment, project)
            work["base"] = experiment.commit
            work["path"] = _work_tree(
                project,
                experiment.id,
                start or _head(project),
                at=experiment.commit,
            )
            return work["path"]

        def fix_check(reply: FixResponse) -> str:
            if reply.commit:
                return _check_commit(work["path"], reply.commit, work["base"])
            if _git(work["path"], "status", "--porcelain"):
                return "The worktree has uncommitted changes; commit or discard them."
            return ""

        response = ask(
            state,
            "Fix",
            data,
            FixResponse,
            FIX_CAPABILITIES,
            role="author",
            workspace=fix_workspace,
            check=fix_check,
        )

        def retry(message: str) -> Command[Literal["fix", "select"]]:
            return _next("fix", state, "author", response, feedback=message)

        wanted = sorted(item["id"] for item in fixing["findings"])
        given = sorted(item.id for item in response.responses)
        if given != wanted:
            return retry("Answer every finding exactly once: " + ", ".join(wanted))
        experiment = project.vault.load(state["current"])
        problem = _apply_fix(
            project,
            experiment,
            kind,
            response,
            snapshot,
            leaderboard=state.get("leaderboard"),
        )
        if problem:
            project.vault.save(experiment, overwrite=True)
            return retry(problem)
        outside = _scope_changes(project, experiment.id, snapshot["scope"])
        if outside:
            experiment.researcher = {
                "stage": _stage(kind),
                "reason": "scope",
                "findings": [_scope_finding(outside)],
                "records": outside,
            }
        project.vault.save(experiment, overwrite=True)
        return _next("select", state, "author", response, feedback="")

    def meta_review(
        state: ResearchState,
    ) -> Command[Literal["meta_review", "select"]]:
        experiment = project.vault.load(state["current"])
        pending = dict(experiment.meta_pending)
        kind = str(pending["kind"])
        task = _task(state["task"], project)
        parent = project.vault.load(str(experiment.parent_id))
        data: dict[str, Any] = {
            "stage": kind,
            # The whole study, so a ruling can weigh the experiment against it.
            "task": _describe(task),
            "metrics": _metrics(task),
            "project_setup": _project_setup(project),
            "tree": _tree(state, project),
            "parent": _describe(parent),
            "experiment": _describe(experiment),
            "open_findings": pending["findings"],
            "thread": _thread(experiment),
            "command": state["command"],
        }
        evidence = None
        if kind == "result":
            evidence = _evidence(
                experiment, project, leaderboard=state.get("leaderboard")
            )
            data.update(evidence)
        if kind == "code":
            data["diff"] = _diff(experiment, project)
        response = ask(
            state,
            "Meta review",
            data,
            MetaReviewResponse,
            [*REVIEW_CAPABILITIES, "shell.execute"],
            role="meta_review",
            workspace=lambda: _experiment_tree(experiment, project),
        )

        def retry(message: str) -> Command[Literal["meta_review", "select"]]:
            return _next(
                "meta_review", state, "meta_review", response, feedback=message
            )

        wanted = sorted(item["id"] for item in pending["findings"])
        given = sorted(item.finding_id for item in response.rulings)
        if given != wanted:
            return retry("Rule on every open finding once: " + ", ".join(wanted))
        problem = _check_evidence(response.evidence, [evidence] if evidence else [])
        if problem:
            return retry(problem)
        experiment = project.vault.load(state["current"])
        _rule(experiment, kind, pending, response)
        project.vault.save(experiment, overwrite=True)
        _event(
            project,
            "meta_review",
            experiment=experiment.id,
            stage=kind,
            rulings={item.finding_id: item.ruling for item in response.rulings},
        )
        return _next("select", state, "meta_review", response, feedback="")

    def researcher(
        state: ResearchState,
    ) -> Command[Literal["researcher", "select"]]:
        experiment = project.vault.load(state["current"])
        task = _task(state["task"], project)
        data = {
            "task": _describe(task),
            "experiment": _describe(experiment),
            "question": experiment.researcher,
            "thread": _thread(experiment),
            "tree": _tree(state, project),
        }
        response = ask(
            state,
            "Researcher",
            data,
            ResearcherResponse,
            ["record.read", "workflow.user_input"],
            approval=RESEARCHER,
        )
        experiment = project.vault.load(state["current"])
        _answer(experiment, response)
        project.vault.save(experiment, overwrite=True)
        return Command(update={"feedback": ""}, goto="select")

    def summarize(state: ResearchState) -> Command[Literal["summarize", "select"]]:
        task = _task(state["task"], project)
        tree = _tree(state, project)
        data = {
            "task": _describe(task),
            "metrics": _metrics(task),
            "tree": tree,
            "best_results": _best_results(state, project),
            "disputed": _disputed_events(tree),
            "provisional": _provisional(tree),
            "reopened": int(getattr(task, "acceptance_rounds", 0) or 0),
            "acceptance_feedback": getattr(task, "acceptance_log", None) or [],
        }
        response = ask(
            state,
            "Summarize",
            data,
            SummaryResponse,
            ["record.read", "tracking.run.read"],
            role="author",
        )
        task = _task(state["task"], project)
        task.report = response.report
        project.vault.save(task, overwrite=True)
        _event(project, "study.summarized", report=_short(response.report, 600))
        return _next("select", state, "author", response, feedback="")

    def accept(state: ResearchState) -> Command[Literal["accept", "select"]]:
        task = _task(state["task"], project)
        tree = _tree(state, project)
        experiments = [project.vault.load(item["id"]) for item in tree]
        evidence = {
            item.id: _evidence(item, project, leaderboard=state.get("leaderboard"))
            for item in experiments
            if item.commit
        }
        data = {
            "task": _describe(task),
            "metrics": _metrics(task),
            "report": getattr(task, "report", ""),
            "tree": tree,
            "evidence": evidence,
            "disputed": _disputed_events(tree),
            "provisional": _provisional(tree),
            "command": state["command"],
            "reopen_allowed": int(getattr(task, "acceptance_rounds", 0) or 0)
            < state["acceptance_rounds"],
        }
        response = ask(
            state,
            "Acceptance review",
            data,
            AcceptanceResponse,
            REVIEW_CAPABILITIES,
            role="accept_review",
        )

        def retry(message: str) -> Command[Literal["accept", "select"]]:
            return _next("accept", state, "accept_review", response, feedback=message)

        problem = _check_evidence(response.evidence, list(evidence.values()))
        if problem:
            return retry(problem)
        known = {item.id: item for item in experiments}
        if (response.outcome == "reopen") != bool(response.reopen):
            return retry("Send `reopen` entries exactly when the outcome is `reopen`.")
        if any(item.record_id not in known for item in response.reopen):
            return retry("Reopen only experiments of this study.")
        task = _task(state["task"], project)
        count = int(getattr(task, "acceptance_rounds", 0) or 0)
        log = [*(getattr(task, "acceptance_log", None) or [])]
        entry: dict[str, Any] = {
            "round": count + 1,
            "outcome": response.outcome,
            "caveats": response.caveats,
            "sources": response.sources,
            "agent": response.agent,
        }
        if response.outcome == "reopen" and count < state["acceptance_rounds"]:
            task.acceptance_rounds = count + 1
            task.report = None
            task.acceptance = None
            for item in response.reopen:
                experiment = known[item.record_id]
                _reopen(experiment, count + 1, item.findings)
                project.vault.save(experiment, overwrite=True)
            entry["reopened"] = [item.record_id for item in response.reopen]
            task.acceptance_log = [*log, entry]
        else:
            caveats = list(response.caveats)
            outcome = response.outcome
            if outcome == "reopen":
                # The budget is spent: record what stays open.
                outcome = "not_accepted"
                caveats += [
                    f"{item.record_id}: {finding.claim}"
                    for item in response.reopen
                    for finding in item.findings
                ]
            task.acceptance = {"outcome": outcome, "caveats": caveats}
            task.acceptance_log = [*log, entry]
        project.vault.save(task, overwrite=True)
        _event(
            project,
            "acceptance",
            outcome=response.outcome,
            reopened=entry.get("reopened"),
            caveats=[_short(item) for item in response.caveats] or None,
        )
        return _next("select", state, "accept_review", response, feedback="")

    def triage(state: ResearchState) -> Command[Literal["triage", "select"]]:
        experiment = project.vault.load(state["current"])
        tree = _tree(state, project)
        depth = _record_depth(experiment, state["task"], project)
        remaining = max(state["max_experiments"] - len(tree), 0)
        can_follow_up = depth < state["max_depth"] and remaining > 0
        data = {
            "experiment": _describe(experiment),
            "depth": depth,
            "remaining": remaining,
            "can_follow_up": can_follow_up,
            "tree": tree,
        }
        response = ask(
            state,
            "Triage",
            data,
            TriageResponse,
            ["record.read", "workflow.user_input"],
            approval=_approval(state),
        )
        if response.decision == "follow-up" and not can_follow_up:
            reason = (
                f"Cannot follow up: maximum depth {state['max_depth']} or "
                f"experiment limit {state['max_experiments']} reached."
            )
            return Command(update={"feedback": reason}, goto="triage")
        experiment.triage = response.decision
        experiment.triage_reason = response.reason
        project.vault.save(experiment, overwrite=True)
        _event(
            project,
            "triage",
            experiment=experiment.id,
            decision=response.decision,
            reason=_short(response.reason),
        )
        return Command(update={"feedback": ""}, goto="select")

    def dispatch(state: ResearchState) -> Command[Literal["dispatch", "select"]]:
        """Run every experiment with work in its own session, then watch them."""
        study = _session()
        tree = _tree(state, project)
        remaining = max(state["max_experiments"] - len(tree), 0)
        work = [item["id"] for item in tree if _has_work(item, remaining)]
        latest = {
            entry.get("label"): entry
            for entry in sessions.sessions(project, parent=study)
        }
        failed = [
            latest[record_id]
            for record_id in work
            if latest.get(record_id, {}).get("status") == "failed"
        ]
        # An experiment whose session a person stopped ends there.
        for record_id in work:
            entry = latest.get(record_id) or {}
            if entry.get("status") == "stopped":
                _stopped(record_id, "a person", project)
        if any(
            latest.get(record_id, {}).get("status") == "stopped" for record_id in work
        ):
            return Command(update={"feedback": ""}, goto="select")
        if failed:
            entry = failed[0]
            response = ask(
                state,
                "Experiment session failed",
                {
                    "experiment": entry["label"],
                    "workflow_session_id": entry["workflow_session_id"],
                    "error": entry.get("error", ""),
                    "log": str(
                        sessions.log_path(project, entry["workflow_session_id"])
                    ),
                },
                SessionFailureResponse,
                ["workflow.user_input"],
            )
            if response.decision == "fail":
                if not response.reason:
                    return Command(
                        update={"feedback": "Give the reason the experiment failed."},
                        goto="dispatch",
                    )
                _failed(entry["label"], response.reason, state, project)
            else:
                _start_experiment(entry["label"], state, project)
            return Command(update={"feedback": ""}, goto="select")
        active = [
            entry
            for entry in latest.values()
            if entry.get("status") in ("queued", "running")
        ]
        slots = state["parallel"] - len(active)
        for record_id in work:
            entry = latest.get(record_id)
            if entry and entry.get("status") in (
                "queued",
                "running",
                "waiting",
                "paused",
            ):
                continue
            if slots <= 0:
                break
            _start_experiment(record_id, state, project)
            slots -= 1

        # Sleep until an experiment session changes (it finished, waits for a
        # person, failed, or goes on after an answer), a person adds a
        # hypothesis, or asks this session to pause.
        def statuses() -> tuple[Any, ...]:
            return (
                sorted(
                    (entry["workflow_session_id"], str(entry.get("status")))
                    for entry in sessions.sessions(project, parent=study)
                ),
                sessions.control(project, study)["nudge"],
            )

        before = statuses()
        while statuses() == before and not sessions.pause_requested(project, study):
            time.sleep(state.get("poll") or 10.0)
        return Command(update={"feedback": ""}, goto="select")

    def done(state: ResearchState) -> dict[str, str]:
        tree, best, acceptance = [], [], None
        if state.get("task"):
            tree = _tree(state, project)
            best = _best_results(state, project)
            acceptance = getattr(_task(state["task"], project), "acceptance", None)
        summary = _format_summary(tree, best, acceptance)
        return {"final": markdown.section("## Done") + "\n\n" + summary}

    builder = StateGraph(ResearchState)
    for name, function in (
        ("initialize", initialize),
        ("select", select),
        ("setup", setup),
        ("draft", draft),
        ("design", design),
        ("implement", implement),
        ("launch", launch),
        ("wait", wait),
        ("analyze", analyze),
        ("review_design", review_design),
        ("review_code", review_code),
        ("review_result", review_result),
        ("fix", fix),
        ("meta_review", meta_review),
        ("researcher", researcher),
        ("summarize", summarize),
        ("accept", accept),
        ("triage", triage),
        ("dispatch", dispatch),
        ("done", done),
    ):
        builder.add_node(name, function)
    builder.add_edge(START, "initialize")
    builder.add_edge("done", END)
    return builder.compile(checkpointer=checkpointer)


def _execute(
    executor: ChatExecutor | CliAgent,
    payload: dict[str, Any],
    response_model: type[BaseModel],
    project: Project,
    *,
    workspace: Callable[[], Path] | None = None,
    check: Callable[[Any], str] | None = None,
) -> tuple[BaseModel | None, str]:
    """Answer a step through `executor`, or say why it goes back to the harness.

    Each attempt is logged. The outcome is kept under a key of the step's payload,
    so when LangGraph re-runs the node, for example on resuming after a handback,
    the step is neither answered again nor answered twice.
    """
    cli = isinstance(executor, CliAgent)
    request = payload if cli else _external_payload(payload, project)
    key = hashlib.sha256(
        json.dumps(
            {"executor": executor.model_dump(), "payload": request},
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()[:16]
    directory = _executor_dir(project)
    outcome_path = directory / f"{key}.json"
    rejected = _rejections(directory, payload)
    if rejected > executor.max_attempts:
        # The node keeps rejecting this executor's answers with the same feedback.
        return None, (
            f"The external executor {executor.label()} answered this step "
            f"{rejected - 1} times without meeting the workflow's checks, so it is "
            f"handed back to you. Last feedback: {payload['feedback']}"
        )
    if outcome_path.is_file():
        outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
        if outcome["outcome"] == "accepted":
            return response_model.model_validate(outcome["reply"]), ""
        return None, outcome["handback"]
    step = payload["step"]
    errors: list[str] = []
    for attempt in range(1, executor.max_attempts + 1):
        entry: dict[str, Any] = {
            "step": step,
            "executor": executor.model_dump(),
            "attempt": attempt,
            "key": key,
        }
        try:
            if cli:
                workdir = workspace() if workspace else project.root
                reply, details = run_cli(
                    executor,
                    request,
                    workdir,
                    directory / f"{key}-{attempt}",
                    write=step in WRITE_STEPS,
                )
                entry["run"] = details
            else:
                reply = call_chat(executor, request)
            entry["reply"] = reply
            reply = {name: value for name, value in reply.items() if name != "agent"}
            if "agent" in response_model.model_fields:
                reply["agent"] = agent_id(executor)
            parsed = response_model.model_validate(reply)
            problem = check(parsed) if check else ""
        except ExecutorError as exc:
            error = str(exc)
        except subprocess.CalledProcessError as exc:
            error = f"Preparing the workspace failed: {(exc.stderr or '').strip()}"
        except PydanticValidationError as exc:
            error = f"Response does not match the schema: {exc}"
        else:
            if not problem:
                write_log(directory, step, {**entry, "outcome": "accepted"})
                outcome_path.write_text(
                    json.dumps({"outcome": "accepted", "reply": reply}, default=str),
                    encoding="utf-8",
                )
                return parsed, ""
            error = problem
        errors.append(error)
        write_log(directory, step, {**entry, "error": error})
        request = {**request, "error": error}
    handback = (
        f"The external executor {executor.label()} could not answer this step "
        f"after {executor.max_attempts} attempts, so it is handed back to you. "
        f"Last error: {errors[-1]}"
    )
    outcome_path.write_text(
        json.dumps({"outcome": "handed_back", "handback": handback}),
        encoding="utf-8",
    )
    return None, handback


def _rejections(directory: Path, payload: dict[str, Any]) -> int:
    """How many times in a row the node has sent this step back with its feedback.

    An executor that keeps giving an answer the node rejects would otherwise loop
    without end, since the node asks again with the same feedback.
    """
    path = directory / f"feedback-{payload['step']}.json"
    feedback = payload.get("feedback") or ""
    if not feedback:
        path.unlink(missing_ok=True)
        return 0
    previous = json.loads(path.read_text()) if path.is_file() else {}
    count = previous.get("count", 0) + 1 if previous.get("feedback") == feedback else 1
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"feedback": feedback, "count": count}))
    return count


def _external_payload(payload: dict[str, Any], project: Project) -> dict[str, Any]:
    """The payload for an executor without tools: a diff command becomes text."""
    data = payload["data"]
    command = data.get("diff") if isinstance(data, dict) else None
    if not isinstance(command, str) or not command.startswith("git diff "):
        return payload
    result = subprocess.run(
        shlex.split(command), cwd=project.root, capture_output=True, text=True
    )
    text = result.stdout if result.returncode == 0 else result.stderr
    if len(text) > DIFF_LIMIT:
        text = text[:DIFF_LIMIT] + f"\n[diff truncated at {DIFF_LIMIT} characters]"
    return {**payload, "data": {**data, "diff": command, "diff_text": text}}


def _session() -> str:
    """The workflow session (LangGraph thread) this node runs in."""
    configurable = get_config().get("configurable", {})
    return str(configurable.get("thread_id") or "session")


def _study(project: Project) -> str:
    """The study: this session, or the one that started this experiment session.

    The experiment sessions of a study share its worktrees and branches, so a
    new session for an experiment goes on from the previous one's work.
    """
    session = _session()
    entry = sessions.load(project, session) or {}
    return str(entry.get("parent") or session)


def _git_lock(project: Project) -> FileLock:
    """Serialize worktree changes: parallel sessions share one repository."""
    directory = project.root / ".hiraku" / "locks"
    directory.mkdir(parents=True, exist_ok=True)
    return FileLock(str(directory / "git-worktrees.lock"))


def _event(project: Project, event_type: str, **fields: Any) -> None:
    """Log what the study did, for the people following it."""
    sessions.append_event(project, _session(), event_type, **fields)


def _short(text: Any, limit: int = 240) -> str | None:
    if not text:
        return None
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _executor_dir(project: Project) -> Path:
    """Where this workflow session keeps its executor logs and outcomes."""
    return project.root / ".hiraku" / "executors" / _session()


def _submit(
    experiment: Record, command: list[str], runner: JobRunner, project: Project
) -> tuple[str, str]:
    """Submit the experiment's command from a worktree of its commit.

    Returns why the submission failed (or an empty string) and the job ID.
    """
    commit = str(experiment.commit)
    try:
        directory = _worktree(project, experiment.id, commit)
        job = hiraku_job.prepare_job(
            command,
            project=project,
            record_id=experiment.id,
            directory=directory,
            launcher=runner.launcher,
            attributes=psij.JobAttributes(
                custom_attributes=dict(runner.custom_attributes)
            )
            if runner.custom_attributes
            else None,
        )
        submission = hiraku_job.submit_job(
            job, project=project, executor=runner.executor, url=runner.url
        )
    except subprocess.CalledProcessError as exc:
        return (
            f"Creating a worktree of {commit[:12]} failed: {exc.stderr.strip()}",
            "",
        )
    except (
        HirakuError,
        OSError,
        ValueError,
        psij.SubmitException,
        psij.InvalidJobException,
    ) as exc:
        return f"Submitting the job failed: {exc}", ""
    return "", submission.id


def _worktree(project: Project, record_id: str, commit: str) -> Path:
    """A Git worktree of `commit` for this session and experiment.

    Each commit gets its own worktree, so a fixed experiment never runs in the
    checkout of an earlier commit, and the person's checkout is left alone.
    Returns the directory inside it that corresponds to the project root.
    """
    git = ["git", "-C", str(project.root)]
    top = Path(
        subprocess.run(
            [*git, "rev-parse", "--show-toplevel"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    )
    name = f"{record_id.replace('/', '-')}-{commit[:12]}"
    path = project.root / ".hiraku" / "worktrees" / _study(project) / name
    with _git_lock(project):
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [*git, "worktree", "add", "--detach", str(path), commit],
                check=True,
                capture_output=True,
                text=True,
            )
    return path / project.root.resolve().relative_to(top.resolve())


def _head(project: Project) -> str:
    """The commit checked out in the project, where a study's code starts."""
    return GitRepository(project.root).resolve("HEAD")


def _git(directory: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(directory), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _work_tree(
    project: Project, record_id: str, start: str, *, at: str | None = None
) -> Path:
    """The experiment's writable worktree, on a branch of its own.

    It is created from `start` once, so a later attempt continues from the
    previous one. With `at`, it is moved to that commit first if it is clean,
    for example to fix the commit that a review found wanting.
    Returns the directory inside it that corresponds to the project root.
    """
    top = Path(_git(project.root, "rev-parse", "--show-toplevel"))
    study = _study(project)
    path = (
        project.root
        / ".hiraku"
        / "worktrees"
        / study
        / (record_id.replace("/", "-") + "-work")
    )
    key = (study.partition(":")[2] or study)[:8]
    branch = f"hiraku/research/{key}/{record_id}"
    with _git_lock(project):
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            _git(project.root, "worktree", "add", "-b", branch, str(path), start)
    if path.exists() and at and _git(path, "rev-parse", "HEAD") != at:
        if _git(path, "status", "--porcelain"):
            raise ExecutorError(f"The worktree {path} has uncommitted changes")
        _git(path, "reset", "--hard", at)
    return path / project.root.resolve().relative_to(top.resolve())


def _experiment_tree(experiment: Record, project: Project) -> Path:
    """A read-only view of the experiment's code, or the project before a commit."""
    if not experiment.commit:
        return project.root
    return _worktree(project, experiment.id, str(experiment.commit))


def _check_commit(workdir: Path, commit: str, base: str | None) -> str:
    """Why an agent's reported commit cannot be accepted, or an empty string."""
    try:
        sha = _git(workdir, "rev-parse", "--verify", f"{commit}^{{commit}}")
        head = _git(workdir, "rev-parse", "HEAD")
        dirty = _git(workdir, "status", "--porcelain")
    except subprocess.CalledProcessError:
        return f"Commit {commit!r} does not exist in the worktree."
    if sha != head:
        return f"Commit {commit} is not the worktree's HEAD ({head}); commit there."
    if dirty:
        return "The worktree has uncommitted changes; commit or discard them."
    if base and sha == base:
        return "No new commit: commit your change before you answer."
    if base:
        try:
            _git(workdir, "merge-base", "--is-ancestor", base, sha)
        except subprocess.CalledProcessError:
            return f"Commit {sha} does not build on {base}."
    return ""


def _no_run(submissions: list[Submission], stray: list[dict[str, Any]]) -> str:
    """Why an experiment whose jobs all ended has no run with metrics."""
    if not submissions:
        reason = "No job was submitted for this experiment."
    else:
        latest = submissions[0]
        reason = (
            f"Job {latest.id} ended {latest.status.state} (exit code "
            f"{latest.status.exit_code}) without a run with metrics at the "
            "experiment's commit."
        )
    unrecorded = [run["run_id"] for run in stray if not run["commit"]]
    earlier = [run["run_id"] for run in stray if run["commit"]]
    if unrecorded:
        reason += (
            f" Runs without a commit were left out ({', '.join(unrecorded)}): "
            "the command must record the commit it runs at."
        )
    if earlier:
        reason += f" Runs of other commits were ignored ({', '.join(earlier)})."
    return reason


def _role_clash(agents: dict[str, str] | None, role: str, agent: str) -> str:
    """Reject an agent ID that already acted in another role of this study.

    The ID is self-reported: this catches one conversation doing two jobs by
    mistake, not a deliberate evasion.
    """
    other = (agents or {}).get(agent) if role and agent else None
    if other and other != role:
        return (
            f"Agent ID {agent!r} already acted as {other}; a {role} must be a "
            "different session."
        )
    return ""


def _next(
    goto: str, state: ResearchState, role: str, response: Any, **update: Any
) -> Command[Any]:
    agent = getattr(response, "agent", "")
    agents = {**state.get("agents", {}), **({agent: role} if agent else {})}
    return Command(update={**update, "agents": agents}, goto=goto)


def _setup_problems(project: Project, *, leaderboard: str | None = None) -> list[str]:
    problems = []
    contexts = project.vault.list()
    if not any(
        item.id == "project-setup" and item.type == "context" for item in contexts
    ):
        problems.append(
            "no `project-setup` context says how experiments run in this project"
        )
    leaderboards = Leaderboard.list(project)
    if not leaderboards:
        problems.append(
            "no leaderboard defines where runs are tracked; "
            "create one with `hiraku leaderboard create`"
        )
    elif leaderboard is not None and leaderboard not in leaderboards:
        problems.append(
            f"the leaderboard {leaderboard!r} does not exist (available: "
            f"{', '.join(leaderboards)}); start the study again with one of them"
        )
    elif leaderboard is None and len(leaderboards) > 1:
        problems.append(
            f"several leaderboards ({', '.join(leaderboards)}); start the study "
            "again with the `leaderboard` argument to choose one, or keep only one"
        )
    return problems


def _task(record_id: str, project: Project) -> Record:
    record = project.vault.load(record_id)
    if record.type != "task":
        raise ValidationError(f"Record {record_id!r} must have type: task")
    if not getattr(record, "metrics", None):
        raise ValidationError(f"Task {record_id!r} must declare at least one metric")
    return record


def _metrics(task: Record) -> list[dict[str, Any]]:
    return [dict(item) for item in getattr(task, "metrics", None) or []]


def _sequence(record: Record) -> int:
    """A record's position among its siblings; 0 when missing or not a number."""
    try:
        return int(getattr(record, "sequence", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _children(project: Project) -> dict[str, list[Record]]:
    result: dict[str, list[Record]] = {}
    for record in project.vault.list():
        if record.type == "experiment" and record.parent_id:
            result.setdefault(record.parent_id, []).append(record)
    for records in result.values():
        records.sort(key=lambda item: (_sequence(item), item.id))
    return result


def _ordered(
    task_id: str, children: dict[str, list[Record]]
) -> Iterator[tuple[Record, int]]:
    level = children.get(task_id, [])
    depth = 1
    while level:
        following: list[Record] = []
        for record in level:
            yield record, depth
            following.extend(children.get(record.id, []))
        level, depth = following, depth + 1


def _autonomous(state: ResearchState) -> bool:
    return bool(state.get("autonomous", False))


def _reviews(state: ResearchState) -> list[str]:
    """The review stages that are on: none unless the study is autonomous."""
    return list(state.get("reviews", [])) if _autonomous(state) else []


def _review_on(state: ResearchState, stage: str) -> bool:
    return stage in _reviews(state)


def _approval(state: ResearchState) -> str:
    return AUTONOMOUS if _autonomous(state) else APPROVAL


def _held(experiment: Record) -> bool:
    """An experiment that waits for a fix, a meta review or the researcher."""
    return any(
        getattr(experiment, field, None)
        for field in ("fixing", "meta_pending", "researcher")
    )


def _batch(state: ResearchState, project: Project) -> list[Record]:
    """The experiments under review: the current one's unreviewed siblings.

    An experiment session reviews its own experiment only.
    """
    current = project.vault.load(state["current"])
    if state.get("experiment"):
        return [current]
    siblings = _children(project).get(str(current.parent_id), [])
    return [
        item
        for item in siblings
        if item.commit is None
        and getattr(item, "design_review", None) is None
        and not getattr(item, "review_failed", None)
        and not _held(item)
    ] or [current]


def _create_experiment(
    project: Project, plan: Plan, parent_id: str, sequence: int, reviews: list[str]
) -> Record:
    """Create a designed experiment, with the reviews it is due, if any."""
    return project.vault.create(
        plan.record_id,
        parent_id=parent_id,
        type="experiment",
        state="designed",
        summary=plan.summary,
        hypothesis=plan.hypothesis,
        expected=plan.expected,
        sequence=sequence,
        markdown=f"## Change\n\n{plan.change.strip()}\n",
        **({"review_stages": reviews} if reviews else {}),
    )


def add_hypothesis(
    *, project: Project, arguments: dict[str, Any], plan: dict[str, Any]
) -> str:
    """Add a person's hypothesis to a study as a designed experiment.

    It runs like one the study designed: reviewed first if the study reviews
    designs, then implemented, run and analyzed. Returns its record ID.
    """
    try:
        study = ResearchInput.model_validate(arguments)
        hypothesis = Hypothesis.model_validate(plan)
    except PydanticValidationError as exc:
        raise ValidationError(str(exc)) from exc
    if not study.task:
        raise ValidationError("Only a study with a task takes hypotheses")
    task = _task(study.task, project)
    parent = project.vault.load(hypothesis.parent or task.id)
    if parent.id != task.id:
        if parent.type != "experiment":
            raise ValidationError(f"{parent.id!r} is not an experiment")
        _record_depth(parent, task.id, project)
    existing = [record for record, _ in _ordered(task.id, _children(project))]
    sequence = max((_sequence(record) for record in existing), default=0) + 1
    reviews = list(dict.fromkeys(study.reviews)) if study.autonomous else []
    try:
        record = _create_experiment(project, hypothesis, parent.id, sequence, reviews)
    except HirakuError as exc:
        raise ValidationError(str(exc)) from exc
    return record.id


def _has_work(item: dict[str, Any], remaining: int) -> bool:
    """Whether an experiment of the tree has a step left that can run."""
    if item["step"] == "design":
        return remaining > 0
    return item["step"] in (*WORK_PRIORITIES, "researcher", "waiting")


def _scoped(state: ResearchState, tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The experiments this session works on: one, or the whole tree."""
    if state.get("experiment"):
        return [item for item in tree if item["id"] == state["experiment"]]
    return tree


def _start_experiment(record_id: str, state: ResearchState, project: Project) -> str:
    """Start a detached experiment session under this study session."""
    from hiraku.workflows.langgraph import start_workflow

    study = _session()
    arguments = {
        key: value
        for key, value in (state.get("arguments") or {}).items()
        if key != "parallel"
    }
    arguments.update(task=state["task"], experiment=record_id)
    started = start_workflow(
        study.partition(":")[0],
        arguments,
        project=project,
        detach=True,
        parent=study,
        label=record_id,
    )
    sessions.append_event(
        project,
        study,
        "experiment.started",
        experiment=record_id,
        child=started["workflow_session_id"],
    )
    return str(started["workflow_session_id"])


def _thread(experiment: Record) -> list[dict[str, Any]]:
    return list(getattr(experiment, "reviews", None) or [])


def _log_review(experiment: Record, entry: dict[str, Any]) -> None:
    experiment.reviews = [*_thread(experiment), entry]


def _stage(kind: str) -> str:
    """The review stage a fix belongs to; an acceptance reopen is a result fix."""
    return "result" if kind == "acceptance" else kind


def _limit(experiment: Record, finding: dict[str, Any], source: str) -> None:
    experiment.limitations = [
        *(getattr(experiment, "limitations", None) or []),
        {"id": finding["id"], "claim": finding["claim"], "source": source},
    ]


def _with_limitations(experiment: Record) -> None:
    """Write the recorded limitations into the conclusion."""
    limitations = getattr(experiment, "limitations", None) or []
    if not limitations or not getattr(experiment, "conclusion", None):
        return
    body = str(experiment.conclusion).split("\n\nLimitations:")[0]
    lines = "\n".join(f"- {item['claim']}" for item in limitations)
    experiment.conclusion = f"{body}\n\nLimitations:\n{lines}"


def _approve(experiment: Record, kind: str, by: str) -> None:
    stage = _stage(kind)
    if stage == "design":
        experiment.design_review = "approved"
    elif stage == "code":
        experiment.code_review = experiment.commit
    else:
        experiment.result_review = "approved"
        _with_limitations(experiment)
    experiment.fixing = experiment.meta_pending = experiment.researcher = None
    if getattr(experiment, "review_failed", None):
        experiment.review_failed = None
    if by != "reviewer":
        experiment.approved_by = {
            **(getattr(experiment, "approved_by", None) or {}),
            stage: by,
        }


def _conclude(
    experiment: Record, kind: str, why: str, findings: list[dict[str, Any]]
) -> None:
    """End an experiment whose review did not pass, marked in `review_failed`.

    One that ran keeps its analysis as a provisional result, so triage can still
    follow it up; one that never ran has no result, is inconclusive, and stops.
    """
    stage = _stage(kind)
    ran = stage == "result"
    experiment.fixing = experiment.meta_pending = experiment.researcher = None
    experiment.review_failed = {
        "stage": stage,
        "reason": why,
        "findings": [{"id": item["id"], "claim": item["claim"]} for item in findings],
    }
    experiment.state = "analyzed"
    experiment.result_review = "failed" if ran else "not needed"
    if ran and getattr(experiment, "verdict", None):
        _with_limitations(experiment)
        return
    claims = "; ".join(item["claim"] for item in findings)
    head = "The result" if ran else f"Not run: {stage}"
    head += " did not pass review."
    experiment.verdict = "inconclusive"
    experiment.conclusion = f"{head} {why}: {claims}"
    if not ran:
        experiment.triage = "stop"
        experiment.triage_reason = "The experiment never ran."


def _review(
    experiment: Record,
    kind: str,
    judgement: Judgement,
    rounds: int,
    extra: dict[str, Any],
    project: Project,
) -> None:
    """Record a review, route the experiment on its decision, and log both."""
    outcome = _route_review(experiment, kind, judgement, rounds, extra)
    findings = list(judgement.findings)
    _event(
        project,
        "review",
        experiment=experiment.id,
        stage=kind,
        decision=judgement.decision,
        outcome=outcome,
        blocking=sum(1 for item in findings if item.severity == "blocking"),
        minor=sum(1 for item in findings if item.severity == "minor"),
        finding=_short(next((item.claim for item in findings), None)),
    )


def _route_review(
    experiment: Record,
    kind: str,
    judgement: Judgement,
    rounds: int,
    extra: dict[str, Any],
) -> str:
    """Record a review and route the experiment; return where it went."""
    disputed = _disputed(experiment, kind)
    number = 1 + sum(1 for item in _thread(experiment) if item.get("kind") == kind)
    findings = [
        {"id": f"{kind}-{number}.{index}", **item.model_dump()}
        for index, item in enumerate(judgement.findings, start=1)
    ]
    _log_review(
        experiment,
        {
            "kind": kind,
            "round": number,
            "decision": judgement.decision,
            "findings": findings,
            **extra,
        },
    )
    blocking = [item for item in findings if item["severity"] == "blocking"]
    for item in findings:
        if item["severity"] == "minor":
            _limit(experiment, item, "reviewer")
    if judgement.decision == "approve":
        _approve(experiment, kind, "reviewer")
        return "approved"
    unfixable = [item for item in blocking if item["unfixable"]]
    if unfixable:
        _conclude(experiment, kind, "No fix can resolve it", unfixable)
        return "concluded"
    outside = [item for item in blocking if item["affects"] in ("task", "setup")]
    if outside:
        experiment.researcher = {
            "stage": kind,
            "reason": "finding",
            "findings": blocking,
            "records": [],
        }
        return "researcher"
    sent_back = dict(getattr(experiment, "rounds", None) or {})
    kept = any(item["continues"] in disputed for item in blocking)
    if kept or sent_back.get(kind, 0) >= rounds:
        # Author and reviewer do not converge.
        experiment.meta_pending = {"kind": kind, "findings": blocking}
        return "meta_review"
    sent_back[kind] = sent_back.get(kind, 0) + 1
    experiment.rounds = sent_back
    experiment.fixing = {"kind": kind, "findings": blocking, "snapshot": None}
    return "fix"


def _disputed(experiment: Record, kind: str) -> set[str]:
    """Findings that the author's latest response for this stage disputed."""
    for entry in reversed(_thread(experiment)):
        if entry.get("kind") == "response" and entry.get("stage") == kind:
            return {
                item["id"] for item in entry["responses"] if item["action"] == "dispute"
            }
        if entry.get("kind") == kind:
            return set()
    return set()


def _rule(
    experiment: Record,
    kind: str,
    pending: dict[str, Any],
    response: MetaReviewResponse,
) -> None:
    """Apply a meta review: one ruling per open finding, final for this stage."""
    rulings = {item.finding_id: item for item in response.rulings}
    findings = pending["findings"]
    last = next(
        (
            item
            for item in reversed(_thread(experiment))
            if item.get("kind") == "response" and item.get("stage") == kind
        ),
        {},
    )
    _log_review(
        experiment,
        {
            "kind": "meta",
            "stage": kind,
            "rulings": [item.model_dump() for item in response.rulings],
            "findings": findings,
            "author_responses": last.get("responses", []),
            "sources": response.sources,
            "agent": response.agent,
        },
    )
    experiment.disputed = True
    sustained = [item for item in findings if rulings[item["id"]].ruling == "sustain"]
    for item in findings:
        if rulings[item["id"]].ruling == "limitation":
            _limit(experiment, item, "meta_review")
    if sustained:
        _conclude(experiment, kind, "The meta review sustained", sustained)
    else:
        _approve(experiment, kind, "meta_review")


def _answer(experiment: Record, response: ResearcherResponse) -> None:
    """Apply the researcher's answer to a stopped experiment."""
    question = dict(experiment.researcher)
    kind = str(question["stage"])
    findings = question["findings"]
    _log_review(
        experiment,
        {
            "kind": "researcher",
            "stage": kind,
            "answer": response.answer,
            "note": response.note,
            "findings": findings,
        },
    )
    experiment.researcher = None
    if response.answer == "conclude":
        _conclude(experiment, kind, "The researcher ended it", findings)
    elif response.answer == "accept_risk":
        for item in findings:
            _limit(experiment, item, "researcher")
        if question["reason"] == "finding":
            _approve(experiment, kind, "researcher")
    else:
        # Resolved: the stage's reviewer reviews again, with the thread kept.
        experiment.fixing = None
        setattr(experiment, f"{_stage(kind)}_review", None)


def _reopen(experiment: Record, round_: int, findings: list[Finding]) -> None:
    items = [
        {"id": f"acceptance-{round_}.{index}", **item.model_dump()}
        for index, item in enumerate(findings, start=1)
    ]
    _log_review(
        experiment,
        {"kind": "acceptance", "round": round_, "decision": "fix", "findings": items},
    )
    experiment.fixing = {"kind": "acceptance", "findings": items, "snapshot": None}


def _fingerprint(record: Record) -> str:
    text = json.dumps(record.model_dump(mode="json", exclude={"path"}), default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _scope(project: Project, experiment_id: str) -> dict[str, str]:
    """What a fix to one experiment must leave alone: the task, the setup, others."""
    return {
        item.id: _fingerprint(item)
        for item in project.vault.list()
        if item.id != experiment_id
        and (item.type in ("task", "experiment") or item.id == "project-setup")
    }


def _scope_changes(
    project: Project, experiment_id: str, before: dict[str, str]
) -> list[str]:
    after = _scope(project, experiment_id)
    return sorted(
        key for key in before.keys() | after.keys() if before.get(key) != after.get(key)
    )


def _scope_finding(records: list[str]) -> dict[str, Any]:
    claim = "The fix changed records outside this experiment: " + ", ".join(records)
    evidence = "The records differ from before the fix."
    finding = Finding(claim=claim, evidence=evidence, affects="task")
    return {"id": "scope-1", **finding.model_dump()}


def _plan_of(experiment: Record) -> dict[str, str]:
    return {
        "summary": str(getattr(experiment, "summary", "")),
        "hypothesis": str(getattr(experiment, "hypothesis", "")),
        "expected": str(getattr(experiment, "expected", "")),
        "change": str(experiment.markdown).strip(),
    }


def _snapshot(
    experiment: Record, project: Project, *, leaderboard: str | None = None
) -> dict[str, Any]:
    return {
        "commit": experiment.commit,
        "plan": _plan_of(experiment),
        "runs": sorted(
            run.id
            for run in _matching_runs(experiment, project, leaderboard=leaderboard)
        ),
        "scope": _scope(project, experiment.id),
    }


def _apply_fix(
    project: Project,
    experiment: Record,
    kind: str,
    response: FixResponse,
    snapshot: dict[str, Any],
    *,
    leaderboard: str | None = None,
) -> str:
    """Apply the author's fix and route on what changed; return an error or ''.

    What changed is read from the records and the runs, not from the response.
    """
    stage = _stage(kind)
    changed = False
    if (
        stage != "design"
        and snapshot["runs"]
        and _plan_of(experiment) != snapshot["plan"]
    ):
        plan = snapshot["plan"]
        experiment.summary = plan["summary"]
        experiment.hypothesis = plan["hypothesis"]
        experiment.expected = plan["expected"]
        experiment.markdown = plan["change"] + "\n"
        return (
            "The summary, the hypothesis, the expected outcome and the change are "
            "frozen once runs exist; they were restored. Open a new experiment for a "
            "new idea."
        )
    sha = ""
    if response.commit:
        try:
            sha = GitRepository(project.root).resolve(response.commit)
        except HirakuError as exc:
            return str(exc)
        if not (response.smoke_command.strip() and response.smoke_output.strip()):
            return "Run a smoke test of the change and send its command and output."
    if stage == "design":
        if response.plan:
            plan = response.plan
            if plan.record_id != experiment.id:
                return f"The plan must be for {experiment.id!r}."
            experiment.summary = plan.summary
            experiment.hypothesis = plan.hypothesis
            experiment.expected = plan.expected
            experiment.markdown = f"## Change\n\n{plan.change.strip()}\n"
        changed = _plan_of(experiment) != snapshot["plan"]
    elif stage == "code":
        if sha and sha != snapshot["commit"]:
            _set_commit(experiment, sha, response)
            changed = True
    else:
        known = {
            run.id for run in _all_runs(experiment, project, leaderboard=leaderboard)
        }
        unknown = [
            item.run_id for item in response.excluded_runs if item.run_id not in known
        ]
        if unknown:
            return f"Runs not found for this experiment: {', '.join(unknown)}"
        if response.excluded_runs:
            merged = {
                item["run_id"]: item
                for item in getattr(experiment, "excluded_runs", None) or []
            }
            merged.update(
                {item.run_id: item.model_dump() for item in response.excluded_runs}
            )
            experiment.excluded_runs = list(merged.values())
        runs = sorted(
            run.id
            for run in _matching_runs(experiment, project, leaderboard=leaderboard)
        )
        new_commit = sha and sha != snapshot["commit"]
        if new_commit or runs != snapshot["runs"]:
            if new_commit:
                _set_commit(experiment, sha, response)
                experiment.code_review = None
            else:
                experiment.state = "launched"
            if not _children(project).get(experiment.id):
                # Once follow-ups exist, their parent's triage stays.
                experiment.triage = experiment.triage_reason = None
            experiment.verdict = experiment.conclusion = None
            changed = True
        elif response.verdict and (
            response.verdict != experiment.verdict
            or response.conclusion not in (None, experiment.conclusion)
        ):
            experiment.verdict = response.verdict
            experiment.conclusion = response.conclusion or experiment.conclusion
            changed = True
        experiment.result_review = None
    if any(item.action == "done" for item in response.responses) and not changed:
        return (
            "You reported a fix as done, but nothing observable changed (no new "
            "commit, runs, plan or conclusion). Dispute the finding or record a "
            "limitation instead."
        )
    findings = {item["id"]: item for item in experiment.fixing["findings"]}
    for item in response.responses:
        if item.action == "limitation":
            _limit(experiment, findings[item.id], "author")
    _log_review(
        experiment,
        {
            "kind": "response",
            "stage": stage,
            "responses": [item.model_dump() for item in response.responses],
            "agent": response.agent,
        },
    )
    experiment.fixing = None
    return ""


def _set_commit(
    experiment: Record, sha: str, response: CommitResponse | FixResponse
) -> None:
    experiment.commit = sha
    experiment.state = "implemented"
    experiment.smoke_command = response.smoke_command or None
    experiment.smoke_output = response.smoke_output[-SMOKE_OUTPUT_LIMIT:] or None


def _parent_commit(experiment: Record, project: Project) -> str | None:
    parent = project.vault.load(str(experiment.parent_id))
    return parent.commit if parent.type == "experiment" else None


def _diff(experiment: Record, project: Project) -> str:
    commit = str(experiment.commit)
    return f"git diff {_parent_commit(experiment, project) or commit + '^'} {commit}"


def _step_of(
    experiment: Record,
    depth: int,
    state: ResearchState,
    children: dict[str, list[Record]],
    project: Project,
) -> str:
    # Fix, meta review and researcher states only arise from a review.
    if getattr(experiment, "researcher", None):
        return "researcher"
    if getattr(experiment, "meta_pending", None):
        return "meta_review"
    if getattr(experiment, "fixing", None):
        return "fix"
    if getattr(experiment, "verdict", None):
        if (
            _review_on(state, "result")
            and experiment.state == "analyzed"
            and getattr(experiment, "result_review", None) is None
        ):
            return "review_result"
        if getattr(experiment, "triage", None) is None:
            return "triage"
        if (
            experiment.triage == "follow-up"
            and not children.get(experiment.id)
            and depth < state["max_depth"]
        ):
            return "design"
        return "done"
    if not experiment.commit:
        if (
            _review_on(state, "design")
            and getattr(experiment, "design_review", None) is None
        ):
            return "review_design"
        return "implement"
    if (
        _review_on(state, "code")
        and experiment.state == "implemented"
        and getattr(experiment, "code_review", None) != experiment.commit
    ):
        return "review_code"
    runs = _matching_runs(experiment, project, leaderboard=state.get("leaderboard"))
    if any(run.metrics for run in runs):
        return "analyze"
    if runs or experiment.state == "launched":
        return "waiting"
    return "launch"


def _project_setup(project: Project) -> str:
    """How the project runs jobs; a long or resumed session may have lost it."""
    try:
        return str(project.vault.load("project-setup").markdown)
    except RecordNotFoundError:
        return ""


def _all_runs(
    experiment: Record, project: Project, *, leaderboard: str | None = None
) -> list[Run]:
    if not Leaderboard.list(project):
        return []
    return list(
        Leaderboard.load(project, leaderboard).list_runs(
            project, record_id=experiment.id
        )
    )


def _matching_runs(
    experiment: Record, project: Project, *, leaderboard: str | None = None
) -> list[Run]:
    if not experiment.commit:
        return []
    excluded = {
        item["run_id"] for item in getattr(experiment, "excluded_runs", None) or []
    }
    return [
        run
        for run in _all_runs(experiment, project, leaderboard=leaderboard)
        if run.commit == experiment.commit and run.id not in excluded
    ]


def _left_out_runs(
    experiment: Record, project: Project, *, leaderboard: str | None = None
) -> list[dict[str, Any]]:
    """Runs with metrics that never reach the analysis: not the experiment's commit."""
    if not experiment.commit:
        return []
    return [
        {"run_id": run.id, "commit": run.commit}
        for run in _all_runs(experiment, project, leaderboard=leaderboard)
        if run.metrics and run.commit != experiment.commit
    ]


def _jobs(record_id: str, project: Project) -> list[dict[str, Any]]:
    """The record's submitted jobs, newest first, with their last saved state."""
    return [
        {"job_id": job.id, "state": job.status.state, "exit_code": job.status.exit_code}
        for job in Submission.list(project, record_id=record_id)
    ]


def _runs_by_record(
    left_out: dict[str, list[dict[str, Any]]], *, recorded: bool
) -> dict[str, list[str]]:
    """Run IDs per record whose commit is (or is not) recorded."""
    selected = {
        key: [run["run_id"] for run in runs if bool(run["commit"]) is recorded]
        for key, runs in left_out.items()
    }
    return {key: run_ids for key, run_ids in selected.items() if run_ids}


def _list_runs(runs: dict[str, list[str]]) -> str:
    return "; ".join(f"{key}: {', '.join(run_ids)}" for key, run_ids in runs.items())


def _run_data(run: Run, reason: str = "") -> dict[str, Any]:
    data = {
        "run_id": run.id,
        "job_id": run.job_id,
        "metrics": dict(run.metrics),
        "params": dict(run.params),
        "commit": run.commit,
        "timestamp": run.timestamp.isoformat() if run.timestamp else None,
        "duration": run.duration,
        "url": run.url,
        "raw": dict(run.raw),
    }
    return {**data, "reason": reason} if reason else data


def _evidence(
    experiment: Record, project: Project, *, leaderboard: str | None = None
) -> dict[str, Any]:
    """Every run of the experiment; left-out ones keep a reason, against selection."""
    excluded = {
        item["run_id"]: item["reason"]
        for item in getattr(experiment, "excluded_runs", None) or []
    }
    used, left_out = [], []
    for run in _all_runs(experiment, project, leaderboard=leaderboard):
        if run.id in excluded:
            left_out.append(_run_data(run, excluded[run.id]))
        elif run.commit != experiment.commit:
            left_out.append(_run_data(run, "commit differs from the experiment's"))
        else:
            used.append(_run_data(run))
    names = Leaderboard.list(project)
    return {
        "leaderboard": {
            "name": leaderboard or (names[0] if len(names) == 1 else names)
        },
        "runs": used,
        "excluded_runs": left_out,
    }


def _check_evidence(items: list[Evidence], evidences: list[dict[str, Any]]) -> str:
    """Check cited run values against the data; return an error or ''."""
    runs = {
        run["run_id"]: run
        for evidence in evidences
        for run in [*evidence["runs"], *evidence["excluded_runs"]]
    }
    if runs and not items:
        return "Cite the run values your findings rest on in `evidence`."
    for item in items:
        run = runs.get(item.run_id)
        if run is None:
            return f"Run {item.run_id!r} is not in the data."
        value = run["metrics"].get(item.metric)
        if value is None:
            return f"Run {item.run_id!r} has no metric {item.metric!r}."
        both_nan = math.isnan(value) and math.isnan(item.value)
        if not both_nan and not math.isclose(
            value, item.value, rel_tol=1e-6, abs_tol=1e-9
        ):
            return f"Run {item.run_id!r} has {item.metric} = {value}, not {item.value}."
    return ""


def _disputed_events(tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"id": item["id"], "rulings": entry["rulings"]}
        for item in tree
        for entry in item["reviews"]
        if entry.get("kind") == "meta"
    ]


def _provisional(tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Experiments that ran but whose result did not pass review."""
    return [
        {"id": item["id"], "verdict": item["verdict"], **item["review_failed"]}
        for item in tree
        if item["review_failed"] and item["review_failed"]["stage"] == "result"
    ]


def _tree(state: ResearchState, project: Project) -> list[dict[str, Any]]:
    children = _children(project)
    rows = []
    for record, depth in _ordered(state["task"], children):
        rows.append(
            {
                "id": record.id,
                "parent": record.parent_id,
                "depth": depth,
                "sequence": _sequence(record),
                "step": _step_of(record, depth, state, children, project),
                "summary": getattr(record, "summary", None),
                "commit": record.commit,
                "verdict": getattr(record, "verdict", None),
                "triage": getattr(record, "triage", None),
                "conclusion": getattr(record, "conclusion", None),
                "reviews": getattr(record, "reviews", None) or [],
                "limitations": getattr(record, "limitations", None) or [],
                "disputed": bool(getattr(record, "disputed", False)),
                "review_failed": getattr(record, "review_failed", None),
            }
        )
    return rows


def _record_depth(record: Record, task_id: str, project: Project) -> int:
    depth = 0
    while record.id != task_id:
        if not record.parent_id:
            raise ValidationError(f"{record.id!r} is not under task {task_id!r}")
        record = project.vault.load(record.parent_id)
        depth += 1
    return depth


def _describe(record: Record) -> dict[str, Any]:
    fields = record.model_dump(exclude={"path", "markdown", "fixing"})
    fields["markdown"] = str(record.markdown)
    fields["record_id"] = record.id
    return fields


def _failed(
    record_id: str, reason: str, state: ResearchState, project: Project
) -> None:
    experiment = project.vault.load(record_id)
    repairs = int(getattr(experiment, "repairs", 0) or 0) + 1
    experiment.repairs = repairs
    experiment.failure = reason
    if repairs > state["max_repairs"]:
        experiment.state = "analyzed"
        experiment.verdict = "inconclusive"
        experiment.conclusion = (
            f"Could not be run after {state['max_repairs']} repairs: {reason}"
        )
        experiment.result_review = "not needed"
        experiment.triage = "stop"
    else:
        experiment.commit = None
        experiment.state = "designed"
    project.vault.save(experiment, overwrite=True)
    _event(
        project,
        "experiment.failed",
        experiment=record_id,
        reason=_short(reason),
        repairs=repairs,
        final=repairs > state["max_repairs"] or None,
    )


def _stopped(record_id: str, by: str, project: Project) -> None:
    """End an experiment that a person stopped; it keeps what it has."""
    experiment = project.vault.load(record_id)
    experiment.fixing = None
    experiment.meta_pending = None
    experiment.researcher = None
    experiment.state = "analyzed"
    experiment.verdict = getattr(experiment, "verdict", None) or "inconclusive"
    experiment.conclusion = (
        getattr(experiment, "conclusion", None) or f"Stopped by {by} before it ended."
    )
    experiment.result_review = getattr(experiment, "result_review", None) or (
        "not needed"
    )
    experiment.triage = "stop"
    experiment.triage_reason = f"Stopped by {by}."
    project.vault.save(experiment, overwrite=True)
    _event(project, "experiment.stopped", experiment=record_id, by=by)


def _best_results(state: ResearchState, project: Project) -> list[dict[str, Any]]:
    runs = [
        (run, record)
        for record, _ in _ordered(state["task"], _children(project))
        for run in _matching_runs(record, project, leaderboard=state.get("leaderboard"))
    ]
    results = []
    for metric in _metrics(_task(state["task"], project)):
        candidates = []
        for run, record in runs:
            try:
                numeric = float(run.metrics.get(metric["name"]))
            except (TypeError, ValueError):
                continue
            candidates.append((numeric, run, record))
        if not candidates:
            continue
        numeric, run, record = (
            min(candidates, key=lambda item: item[0])
            if metric["direction"] == "minimize"
            else max(candidates, key=lambda item: item[0])
        )
        results.append(
            {
                "record_id": record.id,
                "run_id": run.id,
                "metric": metric["name"],
                "value": numeric,
                "provisional": bool(getattr(record, "review_failed", None)),
            }
        )
    return results


def _format_summary(
    tree: list[dict[str, Any]],
    best: list[dict[str, Any]],
    acceptance: dict[str, Any] | None = None,
) -> str:
    lines = ["## Experiments", ""]
    if not tree:
        lines.append("No experiments were recorded.")
    for item in tree:
        lines.append(
            f"- `{item['id']}` (parent `{item['parent']}`): "
            f"{item['verdict'] or item['step']}; "
            f"{item.get('conclusion') or item.get('summary') or ''}"
        )
    lines.extend(["", "## Best result", ""])
    if best:
        lines.extend(
            f"`{item['metric']}` = {item['value']} in run `{item['run_id']}` "
            f"for experiment `{item['record_id']}`."
            for item in best
        )
    else:
        lines.append("No metric result is available yet.")
    disputed = [item["id"] for item in tree if item.get("disputed")]
    if disputed:
        lines.extend(["", "## Disputed", "", ", ".join(disputed)])
    if acceptance:
        lines.extend(["", "## Acceptance", "", f"Outcome: {acceptance['outcome']}."])
        lines.extend(f"- {caveat}" for caveat in acceptance.get("caveats", []))
    open_items = [item["id"] for item in tree if item["step"] != "done"]
    lines.extend(["", "## Open questions", "", ", ".join(open_items) or "None."])
    return "\n".join(lines)


def _job_scripts(root: Path, limit: int = 20) -> list[str]:
    found = []
    for path in sorted(root.rglob("*")):
        if len(found) >= limit:
            break
        if not path.is_file() or ".git" in path.parts or ".hiraku" in path.parts:
            continue
        if "job" in path.name.lower() and path.suffix in {".sh", ".sbatch", ".slurm"}:
            found.append(str(path.relative_to(root)))
    return found
