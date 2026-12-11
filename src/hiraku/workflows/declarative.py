"""Validated declarative workflow definitions compiled to native LangGraph."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from collections.abc import Mapping
from typing import Annotated, Any, Literal, TypedDict

import yaml
from langgraph.graph import END, START, StateGraph
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictStr,
    field_validator,
)

from ..errors import ValidationError

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_REFERENCE = re.compile(
    r"\{\{\s*(inputs|steps)\.([a-z][a-z0-9_-]{0,63})(?:\.output)?\s*\}\}"
)
_REFERENCE_ONLY = re.compile(
    r"^\s*\{\{\s*(inputs|steps)\.([a-z][a-z0-9_-]{0,63})(?:\.output)?\s*\}\}\s*$"
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class WorkflowInput(StrictModel):
    type: Literal["text"] = "text"
    required: StrictBool = True
    description: StrictStr = ""


class WorkflowAgent(StrictModel):
    agent: StrictStr
    title: StrictStr = ""


class WorkflowPosition(StrictModel):
    x: int
    y: int


class WorkflowStep(StrictModel):
    id: StrictStr
    type: Literal["agent.invoke"]
    agent: StrictStr
    prompt: StrictStr
    position: WorkflowPosition | None = None

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if not _IDENTIFIER.fullmatch(value):
            raise ValueError("Step IDs must start with a lowercase letter")
        return value


class WorkflowConnection(StrictModel):
    from_: StrictStr | list[StrictStr] = Field(alias="from")
    to: StrictStr

    @field_validator("from_")
    @classmethod
    def validate_sources(cls, value: str | list[str]) -> str | list[str]:
        sources = [value] if isinstance(value, str) else value
        if not sources or len(set(sources)) != len(sources):
            raise ValueError("A connection must have unique source steps")
        return value


class WorkflowDefinition(StrictModel):
    version: Literal[1] = 1
    id: StrictStr
    name: StrictStr
    inputs: dict[StrictStr, WorkflowInput]
    agents: dict[StrictStr, WorkflowAgent]
    steps: list[WorkflowStep]
    connections: list[WorkflowConnection]
    outputs: dict[StrictStr, StrictStr]

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if not _IDENTIFIER.fullmatch(value):
            raise ValueError("Workflow IDs must start with a lowercase letter")
        return value

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Workflow name cannot be blank")
        return value.strip()

    def validate_graph(self) -> WorkflowDefinition:
        input_ids = set(self.inputs)
        agent_ids = set(self.agents)
        step_ids = [step.id for step in self.steps]
        if not self.steps:
            raise ValueError("A workflow must contain at least one step")
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("Step IDs must be unique")
        if len(agent_ids) != len(self.agents):
            raise ValueError("Agent names must be unique")
        for name, agent in self.agents.items():
            if not _IDENTIFIER.fullmatch(name):
                raise ValueError(f"Invalid named agent ID {name!r}")
            if not agent.agent.strip():
                raise ValueError(f"Agent {name!r} must select an ACP harness")

        steps = set(step_ids)
        outgoing: dict[str, set[str]] = defaultdict(set)
        indegree = dict.fromkeys(step_ids, 0)
        connection_targets: set[str] = set()
        for step in self.steps:
            if step.agent not in agent_ids:
                raise ValueError(
                    f"Step {step.id!r} refers to unknown agent {step.agent!r}"
                )
            _validate_references(
                step.prompt,
                input_ids=input_ids,
                step_ids=steps,
                location=f"step {step.id!r} prompt",
            )
        for connection in self.connections:
            sources = (
                [connection.from_]
                if isinstance(connection.from_, str)
                else connection.from_
            )
            if connection.to not in steps:
                raise ValueError(f"Connection targets unknown step {connection.to!r}")
            if connection.to in connection_targets:
                raise ValueError(
                    f"Step {connection.to!r} must use one explicit connection; "
                    "list all join sources together"
                )
            connection_targets.add(connection.to)
            if not set(sources) <= steps:
                missing = sorted(set(sources) - steps)
                raise ValueError(
                    f"Connection refers to unknown source step(s): {missing}"
                )
            if connection.to in sources:
                raise ValueError("A step cannot connect to itself")
            if connection.to in {
                target for source in sources for target in outgoing[source]
            }:
                raise ValueError("Duplicate workflow connection")
            for source in sources:
                outgoing[source].add(connection.to)
                indegree[connection.to] += 1

        roots = [step_id for step_id, degree in indegree.items() if degree == 0]
        queue = deque(roots)
        visited: set[str] = set()
        while queue:
            current = queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            for target in outgoing[current]:
                indegree[target] -= 1
                if indegree[target] == 0:
                    queue.append(target)
        if len(visited) != len(steps):
            raise ValueError("Workflow connections contain a cycle")
        ancestors: dict[str, set[str]] = {step_id: set() for step_id in steps}
        for source in visited:
            pending = list(outgoing[source])
            while pending:
                target = pending.pop()
                if target in ancestors[source]:
                    continue
                ancestors[source].add(target)
                pending.extend(outgoing[target])
        for step in self.steps:
            for kind, reference in _REFERENCE.findall(step.prompt):
                if kind == "steps" and step.id not in ancestors[reference]:
                    raise ValueError(
                        f"Step {step.id!r} refers to {reference!r} without a path"
                    )
        for name, reference in self.outputs.items():
            if not _IDENTIFIER.fullmatch(name):
                raise ValueError(f"Invalid output name {name!r}")
            _validate_references(
                reference,
                input_ids=input_ids,
                step_ids=steps,
                location=f"output {name!r}",
            )
            if not _REFERENCE_ONLY.fullmatch(reference):
                raise ValueError("Workflow outputs must be a single declared reference")
        if not self.outputs:
            raise ValueError("A workflow must declare at least one output")
        return self


def merge_step_outputs(left: dict[str, str], right: dict[str, str]) -> dict[str, str]:
    """Merge independent parallel outputs and reject conflicting writes."""
    merged = dict(left)
    for key, value in right.items():
        if key in merged and merged[key] != value:
            raise ValueError(
                f"Parallel workflow steps wrote conflicting output {key!r}"
            )
        merged[key] = value
    return merged


class DeclarativeState(TypedDict, total=False):
    inputs: dict[str, str]
    steps: Annotated[dict[str, str], merge_step_outputs]
    outputs: dict[str, str]


def parse_workflow_yaml(source: str) -> WorkflowDefinition:
    try:
        value = yaml.safe_load(source)
        if not isinstance(value, dict):
            raise ValueError("Workflow YAML must contain a mapping")
        return WorkflowDefinition.model_validate(value).validate_graph()
    except Exception as exc:
        raise ValidationError(f"Invalid workflow definition: {exc}") from exc


def workflow_yaml(definition: WorkflowDefinition) -> str:
    return yaml.safe_dump(
        definition.model_dump(mode="json", by_alias=True),
        sort_keys=False,
        allow_unicode=True,
    )


def validate_workflow_mapping(value: Mapping[str, Any]) -> WorkflowDefinition:
    try:
        return WorkflowDefinition.model_validate(value).validate_graph()
    except Exception as exc:
        raise ValidationError(f"Invalid workflow definition: {exc}") from exc


def validate_workflow_inputs(
    definition: WorkflowDefinition, values: Mapping[str, Any]
) -> dict[str, str]:
    extra = set(values) - set(definition.inputs)
    if extra:
        raise ValidationError(f"Unknown workflow input(s): {', '.join(sorted(extra))}")
    result: dict[str, str] = {}
    for name, spec in definition.inputs.items():
        if name not in values:
            if spec.required:
                raise ValidationError(f"Missing required workflow input {name!r}")
            result[name] = ""
        elif not isinstance(values[name], str):
            raise ValidationError(f"Workflow input {name!r} must be text")
        else:
            result[name] = values[name]
    return result


def compile_workflow(
    definition: WorkflowDefinition, context: Any, *, checkpointer: Any
):
    """Compile an authoring definition into an ordinary LangGraph StateGraph."""
    definition.validate_graph()
    builder = StateGraph(DeclarativeState)

    for step in definition.steps:

        async def invoke(state: DeclarativeState, current: WorkflowStep = step):
            prompt = render_template(current.prompt, state)
            value = await context.ask(current.agent, prompt, step_id=current.id)
            return {"steps": {current.id: value}}

        builder.add_node(step.id, invoke)

    incoming = {step.id: 0 for step in definition.steps}
    for connection in definition.connections:
        sources = (
            [connection.from_]
            if isinstance(connection.from_, str)
            else connection.from_
        )
        for _source in sources:
            incoming[connection.to] += 1
    for step in definition.steps:
        if incoming[step.id] == 0:
            builder.add_edge(START, step.id)
    for connection in definition.connections:
        sources = (
            [connection.from_]
            if isinstance(connection.from_, str)
            else connection.from_
        )
        builder.add_edge(sources[0] if len(sources) == 1 else sources, connection.to)
    terminals = {step.id for step in definition.steps}
    for connection in definition.connections:
        sources = (
            [connection.from_]
            if isinstance(connection.from_, str)
            else connection.from_
        )
        terminals.difference_update(sources)

    async def collect_outputs(state: DeclarativeState):
        return {
            "outputs": {
                name: render_template(reference, state)
                for name, reference in definition.outputs.items()
            }
        }

    builder.add_node("__collect_outputs", collect_outputs)
    for terminal in terminals:
        builder.add_edge(terminal, "__collect_outputs")
    builder.add_edge("__collect_outputs", END)
    return builder.compile(checkpointer=checkpointer)


def render_template(template: str, state: Mapping[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        kind, name = match.groups()
        if kind == "inputs":
            value = state.get("inputs", {}).get(name)
        else:
            value = state.get("steps", {}).get(name)
        if value is None:
            raise ValueError(f"Workflow reference {kind}.{name} has no value yet")
        return str(value)

    return _REFERENCE.sub(replace, template)


def _validate_references(
    value: str,
    *,
    input_ids: set[str],
    step_ids: set[str],
    location: str,
) -> None:
    residue = _REFERENCE.sub("", value)
    if "{{" in residue or "}}" in residue:
        raise ValueError(f"Unsupported template expression in {location}")
    for kind, name in _REFERENCE.findall(value):
        if kind == "inputs" and name not in input_ids:
            raise ValueError(f"Unknown workflow input {name!r} in {location}")
        if kind == "steps" and name not in step_ids:
            raise ValueError(f"Unknown workflow step {name!r} in {location}")
