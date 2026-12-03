"""Command-line interface for Hiraku projects."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from importlib import metadata
from pathlib import Path
from typing import Any

import click
import yaml
from packaging.requirements import Requirement
from psij import (
    InvalidJobException,
    JobAttributes,
    JobStatus,
    SubmitException,
)
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from rich import box, print_json
from rich.console import Console
from rich.table import Table
from rich.text import Text

from .errors import (
    HirakuError,
    ValidationError,
)
from .examples import Example
from .git import GitRepository, init_code_repository, require_git
from .io import dump_yaml
from .job import (
    Submission,
    observe_submission,
    prepare_job,
    run_local,
    submit_job,
    wait_for_submissions,
)
from .project import Project
from .record import Record, RecordUpdate, validate_identifier
from .tracking import Leaderboard, Run
from .tracking.leaderboard import _leaderboard_path


class CLIContext:
    def __init__(self) -> None:
        self._project: Project | None = None

    @property
    def project(self) -> Project:
        if self._project is None:
            self._project = Project.discover()
        return self._project


class HirakuGroup(click.Group):
    def invoke(self, ctx: click.Context) -> Any:
        try:
            return super().invoke(ctx)
        except (
            HirakuError,
            PydanticValidationError,
            InvalidJobException,
            SubmitException,
            ValueError,
        ) as exc:
            raise click.ClickException(str(exc)) from exc


def _json_value(value: Any) -> Any:
    if isinstance(value, Record):
        return {
            **_json_value(value.metadata),
            "id": value.id,
            "markdown": value.markdown,
        }
    if isinstance(value, Run):
        return {
            "id": value.id,
            "job_id": value.job_id,
            "metrics": _json_value(value.metrics),
            "params": _json_value(value.params),
            "record_id": value.record_id,
            "commit": value.commit,
            "timestamp": _json_value(value.timestamp),
            "duration": value.duration,
            "url": value.url,
            "raw": _json_value(value.raw),
        }
    if isinstance(value, BaseModel):
        return _json_value(value.model_dump())
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [_json_value(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def _emit_json(value: Any, pretty: bool = False) -> None:
    serialized = json.dumps(_json_value(value), sort_keys=True, ensure_ascii=False)
    if not pretty:
        click.echo(serialized)
    else:
        print_json(json=serialized)


def _validate_json_options(json_output: bool, pretty: bool) -> None:
    if pretty and not json_output:
        raise ValidationError("--pretty requires --json")


def _print_table(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    table = Table(box=box.SIMPLE_HEAD, header_style="bold cyan", show_edge=False)
    for column in columns:
        table.add_column(column, overflow="fold")
    for row in rows:
        table.add_row(
            *(
                item if isinstance(item, Text) else "" if item is None else str(item)
                for item in row
            )
        )
    console = Console()
    console.print(table)


def _fields(values: Sequence[str]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for expression in values:
        key, separator, raw = expression.partition("=")
        if not separator or not key:
            raise ValidationError("--set requires KEY=VALUE")
        if key in fields:
            raise ValidationError(f"Field {key!r} was supplied more than once")
        try:
            fields[key] = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise ValidationError(f"Invalid YAML for {key!r}: {exc}") from exc
    return fields


def _names(raw: str | None, label: str) -> list[str]:
    if raw is None:
        return []
    names = [item.strip() for item in raw.split(",")]
    if any(not name for name in names) or len(names) != len(set(names)):
        raise ValidationError(f"Invalid {label} names")
    return names


def _markdown(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationError(f"Cannot read {path}: {exc}") from exc


def _edit(path: Path) -> None:
    editor = shlex.split(os.environ.get("EDITOR", "vim"))
    if not editor:
        raise ValidationError("EDITOR must contain a command")
    result = subprocess.run([*editor, str(path)], check=False)
    if result.returncode:
        raise ValidationError(f"Editor exited with status {result.returncode}")


def _edit_recoverable(path: Path, loader: Callable[[], Any], label: str) -> Any:
    try:
        loader()
    except (ValidationError, PydanticValidationError) as exc:
        if not path.is_file():
            raise
        click.echo(
            f"Warning: {label} is invalid: {exc}\nOpening {path} for recovery.",
            err=True,
        )
    _edit(path)
    return loader()


def _extra_status(extra: str, requirements: Sequence[str]) -> str:
    missing = False
    incompatible = False
    for raw in requirements:
        requirement = Requirement(raw)
        if requirement.marker is None or not requirement.marker.evaluate(
            {"extra": extra}
        ):
            continue
        # Ignore base requirements that also apply without selecting an extra.
        if requirement.marker.evaluate({"extra": ""}):
            continue
        try:
            version = metadata.version(requirement.name)
        except metadata.PackageNotFoundError:
            missing = True
        else:
            if not requirement.specifier.contains(version, prereleases=True):
                incompatible = True
    if missing:
        return "not installed"
    return "incompatible" if incompatible else "available"


def _show_version(ctx: click.Context, param: click.Parameter, value: bool) -> None:
    if not value or ctx.resilient_parsing:
        return
    distribution = metadata.distribution("hiraku")
    click.echo(f"hiraku {distribution.version}")
    click.echo(f"Executable: {Path(sys.argv[0]).absolute()}")
    click.echo(f"Python: {sys.executable} ({sys.version.split()[0]})")
    click.echo("Extras:")
    for extra in sorted(distribution.metadata.get_all("Provides-Extra") or []):
        click.echo(f"  {extra}: {_extra_status(extra, distribution.requires or [])}")
    ctx.exit()


@click.group(name="hiraku", cls=HirakuGroup)
@click.option(
    "--version",
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=_show_version,
    help="Show version and installation details.",
)
@click.pass_context
def main(ctx: click.Context) -> None:
    """Manage research records, leaderboards, job submissions, and workflows."""
    ctx.ensure_object(CLIContext)


def _serve_mcp() -> None:
    """Serve the Hiraku project discovered from the current directory over stdio."""
    try:
        from .mcp import create_server

        server = create_server(Project.discover())
    except ModuleNotFoundError as exc:
        if exc.name == "mcp" or (exc.name or "").startswith("mcp."):
            raise click.ClickException(
                "MCP support requires the MCP SDK dependency to be installed"
            ) from exc
        raise
    server.run(transport="stdio")


@main.group("mcp")
def mcp_group() -> None:
    """Install, remove, or serve the Hiraku MCP server."""


@mcp_group.command("serve")
def mcp_serve_command() -> None:
    """Serve the Hiraku project discovered from the current directory over stdio."""
    _serve_mcp()


@mcp_group.command("install")
def mcp_install_command() -> None:
    """Install the Hiraku MCP server in supported client configurations."""
    project = Project.discover()
    project.install_mcp()
    click.echo(f"Installed Hiraku MCP server for {project.root}")


@main.command("serve")
@click.option("--port", type=click.IntRange(1, 65535), default=8765, show_default=True)
@click.option("--no-browser", is_flag=True, help="Do not open a browser window.")
@click.pass_obj
def serve_command(state: CLIContext, port: int, no_browser: bool) -> None:
    """Serve a local web page to watch workflow sessions and answer them."""
    from .server import serve

    serve(state.project, port=port, open_browser=not no_browser)


@main.command("init")
@click.argument("path", required=False, type=click.Path(path_type=Path))
@click.option(
    "--git", "init_git", is_flag=True, help="Initialize the code Git repository."
)
def init_command(
    path: Path | None,
    init_git: bool,
) -> None:
    """Initialize PATH (default: current directory)."""
    root = path if path is not None else Path.cwd()
    if init_git:
        require_git()
    absolute_root = root.expanduser().absolute()
    markers = [absolute_root / "hiraku.yml"]
    if absolute_root.is_dir():
        markers.extend(
            child / "hiraku.yml"
            for child in absolute_root.iterdir()
            if child.is_dir() and not child.name.startswith(".")
        )
    existing_marker = next((marker for marker in markers if marker.is_file()), None)
    if existing_marker is not None:
        project = Project.load(existing_marker)
        message = "Hiraku project already initialized"
    else:
        project = Project.create(root)
        message = "Initialized Hiraku project"
    if init_git:
        init_code_repository(project)
    click.echo(f"{message} at {project.path}")


@main.group("example")
def example_group() -> None:
    """List and create examples."""


@example_group.command("list")
def example_list_command() -> None:
    """List available examples."""
    rows = []
    for name in Example.list():
        example = Example.load(Example.source(name))
        rows.append((name, example.title, example.description))
    _print_table(("name", "title", "description"), rows)


@example_group.command("create")
@click.argument("example")
@click.argument("path", required=False, type=click.Path(path_type=Path))
@click.option(
    "--with-results",
    "results",
    is_flag=True,
    help="Copy the example's prepared records and tracked runs.",
)
@click.option(
    "--git", "init_git", is_flag=True, help="Initialize the code Git repository."
)
def example_create_command(
    example: str,
    path: Path | None,
    results: bool,
    init_git: bool,
) -> None:
    """Create PATH from an available EXAMPLE (default: ./EXAMPLE).

    Copies example files and sets up agent integrations without network access.
    """
    validate_identifier(example, label="example name")
    root = path if path is not None else Path(example)
    if init_git:
        require_git()
    project = Project.load(Example.create(example, root, with_results=results))
    project._install_agent_resources()
    if init_git:
        init_code_repository(project)
    click.echo(f"Copied Hiraku example to {project.root}")


@main.group("record")
def record_group() -> None:
    """Manage research records."""


@record_group.command("create")
@click.argument("record_id")
@click.option("--title")
@click.option("--parent", "parent_id")
@click.option("--related-to", multiple=True)
@click.option("--type")
@click.option("--commit")
@click.option("--markdown-file", type=click.Path(path_type=Path))
@click.option("--set", "set_values", multiple=True, metavar="KEY=VALUE")
@click.pass_obj
def record_create(
    state: CLIContext,
    record_id: str,
    title: str | None,
    parent_id: str | None,
    related_to: tuple[str, ...],
    type: str | None,
    commit: str | None,
    markdown_file: Path | None,
    set_values: tuple[str, ...],
) -> None:
    """Create a root or child record."""
    fields = _fields(set_values)
    if any(key in fields for key in ("id", "title", "parent_id", "related_to")):
        raise ValidationError(
            "Use the record_id argument and dedicated metadata options"
        )
    if type is not None:
        fields["type"] = type
    if title is not None:
        fields["title"] = title
    if commit is not None:
        fields["commit"] = GitRepository(state.project.root).resolve(commit)
    record = state.project.vault.create(
        record_id,
        parent_id=parent_id,
        related_to=list(related_to),
        markdown=_markdown(markdown_file),
        **fields,
    )
    target = state.project.vault.file_path(record.id)
    click.echo(f"Created a new record {record.id!r} at {target}")


@record_group.command("list")
@click.option("--json", "json_output", is_flag=True)
@click.option("--pretty", is_flag=True, help="Pretty-print JSON output.")
@click.pass_obj
def record_list(state: CLIContext, json_output: bool, pretty: bool) -> None:
    """List all research records."""
    _validate_json_options(json_output, pretty)
    records = state.project.vault.list()
    if json_output:
        _emit_json(records, pretty=pretty)
    else:
        _print_table(
            ("id", "title", "parent", "type", "state"),
            [(r.id, r.title, r.parent_id, r.type, r.state) for r in records],
        )


@record_group.command("show")
@click.argument("record_id")
@click.option("--json", "json_output", is_flag=True)
@click.option("--pretty", is_flag=True, help="Pretty-print JSON output.")
@click.pass_obj
def record_show(
    state: CLIContext,
    record_id: str,
    json_output: bool,
    pretty: bool,
) -> None:
    """Show the document's local fields and Markdown."""
    _validate_json_options(json_output, pretty)
    record = state.project.vault.load(record_id)
    if json_output:
        _emit_json(record, pretty=pretty)
    else:
        click.echo(f"---\n{dump_yaml(record.metadata)}---\n{record.markdown}", nl=False)


@record_group.command("update")
@click.argument("record_id")
@click.option("--related-to", multiple=True)
@click.option("--commit")
@click.option("--set", "set_values", multiple=True, metavar="KEY=VALUE")
@click.option("--markdown-file", type=click.Path(path_type=Path))
@click.pass_obj
def record_update(
    state: CLIContext,
    record_id: str,
    related_to: tuple[str, ...],
    commit: str | None,
    set_values: tuple[str, ...],
    markdown_file: Path | None,
) -> None:
    """Update stored fields; set optional fields to null with --set KEY=null."""
    record = state.project.vault.load(record_id)
    changes = _fields(set_values)
    if "markdown" in changes:
        raise ValidationError("Use --markdown-file to update record Markdown")
    if "id" in changes:
        raise ValidationError("id cannot be updated")
    if related_to:
        changes["related_to"] = list(related_to)
    if commit is not None:
        changes["commit"] = GitRepository(state.project.root).resolve(commit)
    state.project.vault.update(
        record,
        RecordUpdate(
            **changes,
            markdown=(_markdown(markdown_file) if markdown_file is not None else None),
        ),
    )
    click.echo(f"Updated record {record_id}")


@record_group.command("edit")
@click.argument("record_id")
@click.pass_obj
def record_edit(state: CLIContext, record_id: str) -> None:
    """Edit a record's stored Markdown file."""
    record = state.project.vault.load(record_id)
    _edit_recoverable(
        state.project.vault.file_path(record.id),
        lambda: state.project.vault.load(record_id),
        f"Record {record_id!r}",
    )
    click.echo(f"Validated record {record_id}")


@record_group.command("delete")
@click.argument("record_id")
@click.pass_obj
def record_delete(state: CLIContext, record_id: str) -> None:
    """Delete the document at the given OKF ID."""
    state.project.vault.load(record_id)
    state.project.vault.delete(record_id)
    click.echo(f"Deleted record {record_id}")


@record_group.command("tree")
@click.option("--json", "json_output", is_flag=True)
@click.option("--pretty", is_flag=True, help="Pretty-print JSON output.")
@click.pass_obj
def record_tree(state: CLIContext, json_output: bool, pretty: bool) -> None:
    """Show the logical parent tree."""
    _validate_json_options(json_output, pretty)
    records = state.project.vault.list()
    if json_output:
        _emit_json(
            [{"id": r.id, "parent_id": r.parent_id} for r in records],
            pretty=pretty,
        )
        return
    children: dict[str | None, list[Record]] = {}
    for record in records:
        children.setdefault(record.parent_id, []).append(record)

    known = {record.id for record in records}
    roots = [record for record in records if record.parent_id not in known]
    seen: set[str] = set()
    # Remaining records seed components without roots, such as cycles.
    stack = [(record, 0) for record in reversed(roots + records)]
    while stack:
        record, depth = stack.pop()
        if record.id in seen:
            continue
        seen.add(record.id)
        click.echo("  " * depth + record.id)
        stack.extend(
            (child, depth + 1) for child in reversed(children.get(record.id, []))
        )


@main.group("workflow")
def workflow_group() -> None:
    """List and run project LangGraph workflows."""


@workflow_group.command("list")
@click.option("--json", "json_output", is_flag=True)
@click.option("--pretty", is_flag=True, help="Pretty-print JSON output.")
@click.pass_obj
def workflow_list(state: CLIContext, json_output: bool, pretty: bool) -> None:
    """List project LangGraph workflows."""
    _validate_json_options(json_output, pretty)
    from .workflows.langgraph import workflow_details

    workflows = workflow_details(project=state.project)
    if json_output:
        _emit_json(workflows, pretty=pretty)
        return
    _print_table(
        ("id", "description"),
        [
            (workflow["id"], (workflow["description"] or "").split("\n", 1)[0])
            for workflow in workflows
        ],
    )


@workflow_group.command("graph")
@click.argument("workflow_id")
@click.pass_obj
def workflow_graph_command(state: CLIContext, workflow_id: str) -> None:
    """Print a workflow's LangGraph topology as a Mermaid diagram."""
    from .workflows.langgraph import workflow_mermaid

    click.echo(workflow_mermaid(workflow_id, project=state.project), nl=False)


_ARGUMENTS_FILE = click.option(
    "--arguments-file",
    type=click.File("r", encoding="utf-8"),
    help="JSON object with the arguments; use - for standard input.",
)


def _arguments(arguments_file: Any, *, name: str = "arguments") -> dict[str, Any]:
    if arguments_file is None:
        return {}
    try:
        arguments = json.load(arguments_file)
    except ValueError as exc:
        raise ValidationError(f"Cannot read {name}: {exc}") from exc
    if not isinstance(arguments, dict):
        raise ValidationError(f"{name.capitalize()} must be a JSON object")
    return arguments


_DETACH = click.option(
    "--detach",
    is_flag=True,
    help="Advance the session in a background runner and return at once.",
)


@workflow_group.command("start")
@click.argument("workflow_id")
@_ARGUMENTS_FILE
@_DETACH
@click.option("--pretty", is_flag=True, help="Pretty-print the JSON response.")
@click.pass_obj
def workflow_start(
    state: CLIContext,
    workflow_id: str,
    arguments_file: Any,
    detach: bool,
    pretty: bool,
) -> None:
    """Start a LangGraph workflow and print its interrupt or result."""
    from .workflows.langgraph import start_workflow

    _emit_json(
        start_workflow(
            workflow_id,
            _arguments(arguments_file),
            project=state.project,
            detach=detach,
        ),
        pretty=pretty,
    )


@workflow_group.command("status")
@click.argument("workflow_session_id")
@click.option("--pretty", is_flag=True, help="Pretty-print JSON output.")
@click.pass_obj
def workflow_status_command(
    state: CLIContext, workflow_session_id: str, pretty: bool
) -> None:
    """Inspect a checkpointed LangGraph workflow run."""
    from .workflows.langgraph import workflow_status

    _emit_json(
        workflow_status(workflow_session_id, project=state.project), pretty=pretty
    )


@workflow_group.command("resume")
@click.argument("workflow_session_id")
@click.option("--checkpoint-id", required=True, help="Checkpoint ID from status.")
@_ARGUMENTS_FILE
@_DETACH
@click.option("--pretty", is_flag=True, help="Pretty-print the JSON response.")
@click.pass_obj
def workflow_resume_command(
    state: CLIContext,
    workflow_session_id: str,
    checkpoint_id: str,
    arguments_file: Any,
    detach: bool,
    pretty: bool,
) -> None:
    """Resume a paused LangGraph workflow with a JSON response."""
    from .workflows.langgraph import resume_workflow

    _emit_json(
        resume_workflow(
            workflow_session_id,
            _arguments(arguments_file),
            project=state.project,
            checkpoint_id=checkpoint_id,
            detach=detach,
        ),
        pretty=pretty,
    )


@workflow_group.command("run")
@click.argument("workflow_session_id")
@click.option("--checkpoint-id", help="Checkpoint the response answers.")
@click.option("--response", "response_json", help="JSON response to the interrupt.")
@click.option("--pretty", is_flag=True, help="Pretty-print the JSON response.")
@click.pass_obj
def workflow_run_command(
    state: CLIContext,
    workflow_session_id: str,
    checkpoint_id: str | None,
    response_json: str | None,
    pretty: bool,
) -> None:
    """Advance a session until it completes or waits for input.

    This is what a detached runner executes. A new session starts from its
    arguments; one that stopped between steps goes on from its last checkpoint.
    """
    from .workflows.langgraph import run_session

    response = None
    if response_json is not None:
        try:
            response = json.loads(response_json)
        except ValueError as exc:
            raise ValidationError(f"Cannot read response: {exc}") from exc
        if not isinstance(response, dict):
            raise ValidationError("Response must be a JSON object")
    _emit_json(
        run_session(
            workflow_session_id,
            project=state.project,
            response=response,
            checkpoint_id=checkpoint_id,
        ),
        pretty=pretty,
    )


@workflow_group.command("sessions")
@click.option("--parent", help="Only the sessions this session started.")
@click.option("--json", "json_output", is_flag=True)
@click.option("--pretty", is_flag=True, help="Pretty-print JSON output.")
@click.pass_obj
def workflow_sessions_command(
    state: CLIContext, parent: str | None, json_output: bool, pretty: bool
) -> None:
    """List workflow sessions and their runners' status."""
    from .workflows import sessions

    _validate_json_options(json_output, pretty)
    entries = [
        {key: value for key, value in entry.items() if key != "arguments"}
        for entry in sessions.sessions(state.project, parent=parent)
    ]
    if json_output:
        _emit_json(entries, pretty=pretty)
        return
    _print_table(
        ("session", "status", "label", "waiting for", "updated"),
        [
            (
                entry["workflow_session_id"],
                entry.get("status", ""),
                entry.get("label") or "",
                ", ".join(str(step) for step in entry.get("waiting_for") or []),
                entry.get("updated", ""),
            )
            for entry in entries
        ],
    )


def _session_action(name: str, doc: str) -> None:
    @workflow_group.command(name, help=doc)
    @click.argument("workflow_session_id")
    @click.option("--pretty", is_flag=True, help="Pretty-print JSON output.")
    @click.pass_obj
    def command(state: CLIContext, workflow_session_id: str, pretty: bool) -> None:
        from .workflows import langgraph

        action = getattr(langgraph, f"{name}_session")
        _emit_json(action(workflow_session_id, project=state.project), pretty=pretty)


_session_action("pause", "Pause a running session after its current step.")
_session_action("continue", "Go on with a paused, stopped, failed or queued session.")
_session_action("stop", "Stop a session, the sessions it started and their jobs.")


@workflow_group.command("guide")
@click.argument("workflow_session_id")
@click.argument("text")
@click.pass_obj
def workflow_guide_command(
    state: CLIContext, workflow_session_id: str, text: str
) -> None:
    """Give guidance to a session's next step that asks for an answer."""
    from .workflows import sessions

    if sessions.load(state.project, workflow_session_id) is None:
        raise ValidationError(f"Workflow session {workflow_session_id!r} was not found")
    note = sessions.add_guidance(state.project, workflow_session_id, text, by="cli")
    sessions.append_event(
        state.project, workflow_session_id, "guidance.added", note=note["id"], text=text
    )
    _emit_json(note, pretty=False)


@workflow_group.command("hypothesis")
@click.argument("workflow_session_id")
@_ARGUMENTS_FILE
@click.pass_obj
def workflow_hypothesis_command(
    state: CLIContext, workflow_session_id: str, arguments_file: Any
) -> None:
    """Add a hypothesis to a running study (record_id, summary, hypothesis, ...)."""
    from .workflows.langgraph import add_hypothesis

    _emit_json(
        add_hypothesis(
            workflow_session_id,
            _arguments(arguments_file, name="hypothesis"),
            project=state.project,
        ),
        pretty=False,
    )


@workflow_group.command("events")
@click.argument("workflow_session_id", required=False)
@click.option("--since", type=int, default=0, help="Only events after this number.")
@click.pass_obj
def workflow_events_command(
    state: CLIContext, workflow_session_id: str | None, since: int
) -> None:
    """Print logged session events as JSON lines, of one session or all."""
    from .workflows import sessions

    for event in sessions.events(state.project, workflow_session_id, since=since):
        click.echo(json.dumps(event))


@main.group("job")
def job_group() -> None:
    """Submit, inspect, and cancel PSI/J jobs."""


def _exit_job(status: JobStatus) -> None:
    code = status.exit_code
    if code is None:
        code = {"COMPLETED": 0, "CANCELED": 130}.get(status.state.name, 1)
    if status.message:
        click.echo(status.message, err=True)
    raise click.exceptions.Exit(128 - code if code < 0 else code)


@job_group.command("submit")
@click.argument("command", required=True, nargs=-1, type=click.UNPROCESSED)
@click.option("--record", "record_id")
@click.option(
    "--executor", default="local-detached", show_default=True, help="PSI/J executor."
)
@click.option("--executor-url")
@click.option("--launcher", help="Registered PSI/J launcher name.")
@click.option(
    "--custom-attribute",
    "custom_attributes",
    type=(str, str),
    multiple=True,
    metavar="KEY VALUE",
    help="Executor-specific PSI/J custom attribute.",
)
@click.option("--directory", type=click.Path(path_type=Path))
@click.pass_obj
def job_submit(
    state: CLIContext,
    command: tuple[str, ...],
    record_id: str | None,
    executor: str,
    executor_url: str | None,
    launcher: str | None,
    custom_attributes: tuple[tuple[str, str], ...],
    directory: Path | None,
) -> None:
    """Submit and return history keyed by the original PSI/J job ID as JSON."""
    if executor == "local":
        raise ValidationError(
            "Native local execution cannot recover submission status; "
            "use hiraku run or the local-detached executor"
        )
    job = prepare_job(
        command,
        record_id=record_id,
        project=state.project,
        directory=directory,
        launcher=launcher,
        attributes=JobAttributes(custom_attributes=dict(custom_attributes))
        if custom_attributes
        else None,
    )
    entry = submit_job(job, project=state.project, executor=executor, url=executor_url)
    _emit_json(entry.model_dump(mode="json"))


@main.command("run")
@click.argument("command", required=True, nargs=-1, type=click.UNPROCESSED)
@click.option("--record", "record_id")
@click.option("--launcher", help="Registered PSI/J launcher name.")
@click.option(
    "--custom-attribute",
    "custom_attributes",
    type=(str, str),
    multiple=True,
    metavar="KEY VALUE",
    help="Executor-specific PSI/J custom attribute.",
)
@click.option("--directory", type=click.Path(path_type=Path))
@click.pass_obj
def run(
    state: CLIContext,
    command: tuple[str, ...],
    record_id: str | None,
    launcher: str | None,
    custom_attributes: tuple[tuple[str, str], ...],
    directory: Path | None,
) -> None:
    """Run locally, stream output, and return the command's exit code."""
    job = prepare_job(
        command,
        record_id=record_id,
        project=state.project,
        directory=directory,
        launcher=launcher,
        attributes=JobAttributes(custom_attributes=dict(custom_attributes))
        if custom_attributes
        else None,
    )
    _exit_job(run_local(job, project=state.project))


@job_group.command("status")
@click.argument("job_id")
@click.option("--json", "json_output", is_flag=True)
@click.pass_obj
def job_status(state: CLIContext, job_id: str, json_output: bool) -> None:
    """Sync and show status by full ID or unique nonempty prefix."""
    entry = Submission.from_prefix(state.project, job_id)
    entry.refresh(state.project)
    _show_submission(entry.model_dump(mode="json"), json_output)


_WAIT_TIMEOUT_EXIT = 124
_DURATION = re.compile(r"(\d+(?:\.\d+)?)([smh]?)")
_DURATION_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600}


def _parse_duration(
    ctx: click.Context, param: click.Parameter, value: str | None
) -> timedelta | None:
    if value is None:
        return None
    match = _DURATION.fullmatch(value.strip())
    if match is None:
        raise click.BadParameter("expected seconds or a number ending in s, m or h")
    return timedelta(seconds=float(match[1]) * _DURATION_UNITS[match[2]])


@job_group.command("wait")
@click.argument("job_ids", nargs=-1, required=True)
@click.option("--any", "any_final", is_flag=True, help="Return when one job is final.")
@click.option(
    "--timeout",
    callback=_parse_duration,
    metavar="DURATION",
    help="Give up after this long (e.g. 90, 30m, 2h); exit code 124.",
)
@click.option("--json", "json_output", is_flag=True)
@click.pass_obj
def job_wait(
    state: CLIContext,
    job_ids: tuple[str, ...],
    any_final: bool,
    timeout: timedelta | None,
    json_output: bool,
) -> None:
    """Block until jobs are final, then show them; exit 1 if one failed."""
    entries = [Submission.from_prefix(state.project, job_id) for job_id in job_ids]
    if len({entry.id for entry in entries}) != len(entries):
        raise ValidationError("Each job may be given only once")
    met = wait_for_submissions(
        entries, project=state.project, any_final=any_final, timeout=timeout
    )
    results = [entry.model_dump(mode="json") for entry in entries]
    if json_output:
        _emit_json(results)
    else:
        for result in results:
            _show_submission(result, json_output=False)
    if not met:
        raise click.exceptions.Exit(_WAIT_TIMEOUT_EXIT)
    final = [entry.status for entry in entries if entry.status.final]
    if any(
        status.state != "COMPLETED" or status.exit_code not in (None, 0)
        for status in final
    ):
        raise click.exceptions.Exit(1)


@job_group.command("logs")
@click.argument("job_id")
@click.option("--json", "json_output", is_flag=True)
@click.pass_obj
def job_logs(state: CLIContext, job_id: str, json_output: bool) -> None:
    """Read stdout and stderr by full job ID or unique nonempty prefix."""
    entry = Submission.from_prefix(state.project, job_id)
    streams = entry.logs(state.project)
    if json_output:
        _emit_json(streams)
        return
    for name, contents in streams.items():
        click.echo(f"--- {name} ---")
        if contents is None:
            click.echo("(not available)")
        elif contents:
            click.echo(contents, nl=not contents.endswith("\n"))


@job_group.command("cancel")
@click.argument("job_id")
@click.option("--json", "json_output", is_flag=True)
@click.pass_obj
def job_cancel(state: CLIContext, job_id: str, json_output: bool) -> None:
    """Cancel a job by full ID or unique nonempty prefix."""
    entry = Submission.from_prefix(state.project, job_id)
    entry.cancel(state.project)
    _show_submission(entry.model_dump(mode="json"), json_output)


def _show_submission(result: dict[str, Any], json_output: bool) -> None:
    if json_output:
        _emit_json(result)
    else:
        _print_table(
            ("field", "value"),
            [
                ("id", result["id"]),
                (
                    "command",
                    shlex.join(
                        [
                            result["spec"]["executable"],
                            *result["spec"].get("arguments", []),
                        ]
                    ),
                ),
                ("record_id", result["record_id"]),
                ("submitted_at", result["submitted_at"]),
                ("observed_at", result["observed_at"]),
                ("executor", result["executor"]),
                ("executor_url", result["executor_url"]),
                ("native_id", result["native_id"]),
                *result["status"].items(),
            ],
        )


@job_group.command("list")
@click.option("--record", "record_id")
@click.option("--json", "json_output", is_flag=True)
@click.pass_obj
def job_list(state: CLIContext, record_id: str | None, json_output: bool) -> None:
    """List jobs and status, refreshing nonfinal submissions."""
    submissions = Submission.list(state.project, record_id=record_id)
    entries = [observe_submission(entry, state.project) for entry in submissions]
    for result in entries:
        if "observation_error" in result:
            click.echo(
                f"Warning: cannot sync job {result['id']}: "
                f"{result['observation_error']}",
                err=True,
            )
    if json_output:
        _emit_json(entries)
    else:
        status_colors = {"COMPLETED": "green", "FAILED": "red", "CANCELED": "red"}
        id_width = 8
        while len({entry["id"][:id_width] for entry in entries}) < len(entries):
            id_width += 1
        _print_table(
            (
                "id",
                "record",
                "submitted_at",
                "executor",
                "state",
                "command",
            ),
            [
                (
                    entry["id"][:id_width],
                    entry["record_id"],
                    datetime.fromisoformat(entry["submitted_at"])
                    .astimezone()
                    .strftime("%Y-%m-%d %H:%M:%S"),
                    entry["executor"],
                    Text(
                        entry["status"]["state"],
                        style=status_colors.get(entry["status"]["state"], "white"),
                    ),
                    shlex.join(
                        [
                            entry["spec"]["executable"],
                            *entry["spec"].get("arguments", []),
                        ]
                    ),
                )
                for entry in entries
            ],
        )


@main.group("leaderboard")
def leaderboard_group() -> None:
    """Manage leaderboard definitions and their tracking sources."""


@leaderboard_group.command("list")
@click.option("--json", "json_output", is_flag=True)
@click.option("--pretty", is_flag=True)
@click.pass_obj
def leaderboard_list(state: CLIContext, json_output: bool, pretty: bool) -> None:
    """List leaderboard names without loading their definitions."""
    _validate_json_options(json_output, pretty)
    names = Leaderboard.list(state.project)
    if json_output:
        _emit_json(names, pretty=pretty)
    else:
        _print_table(("name",), [(name,) for name in names])


@leaderboard_group.command("show")
@click.argument("name")
@click.option("--json", "json_output", is_flag=True)
@click.option("--pretty", is_flag=True)
@click.pass_obj
def leaderboard_show(
    state: CLIContext, name: str, json_output: bool, pretty: bool
) -> None:
    """Show validated leaderboard configuration without API keys."""
    _validate_json_options(json_output, pretty)
    data = Leaderboard.load(state.project, name).model_dump(
        mode="json", exclude_none=True
    )
    if json_output:
        _emit_json(data, pretty=pretty)
    else:
        click.echo(dump_yaml(data), nl=False)


@leaderboard_group.command("create")
@click.argument("name")
@click.option(
    "--source",
    "source_type",
    type=click.Choice(["csv", "mlflow", "wandb"]),
    required=True,
)
@click.option(
    "--path",
    type=click.Path(),
    help="Required for CSV. Absolute or project-relative path; supports ${NAME}.",
)
@click.option("--tracking-uri", help="MLflow HTTP(S) tracking server URL.")
@click.option("--experiment-name", help="MLflow experiment name.")
@click.option("--entity", help="W&B account or team.")
@click.option("--project", help="W&B project name.")
@click.pass_obj
def leaderboard_create(
    state: CLIContext, name: str, source_type: str, **options: Any
) -> None:
    """Create a leaderboard; edit its YAML to declare comparison metrics."""
    source = {
        "type": source_type,
        **{key: value for key, value in options.items() if value is not None},
    }
    Leaderboard.create(state.project, name, source)
    click.echo(f"Created leaderboard {name}")


@leaderboard_group.command("edit")
@click.argument("name")
@click.pass_obj
def leaderboard_edit(state: CLIContext, name: str) -> None:
    """Edit a definition and validate it after the editor exits."""
    _edit_recoverable(
        _leaderboard_path(state.project, name),
        lambda: Leaderboard.load(state.project, name),
        f"Leaderboard {name!r}",
    )
    click.echo(f"Validated leaderboard {name}")


@leaderboard_group.command("delete")
@click.argument("name")
@click.pass_obj
def leaderboard_delete(state: CLIContext, name: str) -> None:
    """Delete a definition, leaving its tracked runs untouched."""
    Leaderboard.delete(state.project, name)
    click.echo(f"Deleted leaderboard {name}")


@leaderboard_group.command("runs")
@click.argument("name", required=False)
@click.option(
    "--include-unattributed", is_flag=True, help="Include runs without a record ID."
)
@click.option("--record", "record_id")
@click.option("--metrics")
@click.option("--params")
@click.option("--sort")
@click.option("--ascending", is_flag=True)
@click.option("--descending", is_flag=True)
@click.option("--limit", type=click.IntRange(min=0))
@click.option("--json", "json_output", is_flag=True)
@click.option("--pretty", is_flag=True, help="Pretty-print JSON output.")
@click.pass_obj
def run_list(
    state: CLIContext,
    name: str | None,
    record_id: str | None,
    include_unattributed: bool,
    metrics: str | None,
    params: str | None,
    sort: str | None,
    ascending: bool,
    descending: bool,
    limit: int | None,
    json_output: bool,
    pretty: bool,
) -> None:
    """List attributed runs. Omit NAME to select the sole leaderboard."""
    _validate_json_options(json_output, pretty)
    if ascending and descending:
        raise ValidationError("--ascending and --descending are mutually exclusive")
    if (ascending or descending) and sort is None:
        raise ValidationError("A sort direction requires --sort")
    leaderboard = Leaderboard.load(state.project, name)
    runs = leaderboard.list_runs(
        state.project,
        record_id=record_id,
        include_unattributed=include_unattributed,
        sort=sort,
        ascending=(ascending if ascending or descending else None),
        limit=limit,
    )
    metric_names = (
        _names(metrics, "metric")
        if metrics is not None
        else leaderboard.metric_names(runs)
    )
    param_names = (
        _names(params, "parameter")
        if params is not None
        else list(dict.fromkeys(name for run in runs for name in run.params))
    )
    if json_output:
        _emit_json(runs, pretty=pretty)
    else:
        record_names = {
            item.id: item.title or item.id for item in state.project.vault.list()
        }
        columns = ["id", "record", "timestamp", "duration", "commit"]
        columns.extend(f"param:{name}" for name in param_names)
        columns.extend(metric_names)
        rows = [
            [
                run.id,
                record_names.get(run.record_id, run.record_id),
                run.timestamp or "",
                run.duration,
                run.commit or "",
                *(run.params.get(name) for name in param_names),
                *(run.metrics.get(name) for name in metric_names),
            ]
            for run in runs
        ]
        _print_table(columns, rows)


@main.group("dashboard")
def dashboard_command() -> None:
    """Serve, edit, and manage project dashboards."""


@dashboard_command.command("create")
@click.argument("name", required=False)
@click.option(
    "--template",
    type=click.Choice(["dashboard", "notebook"]),
    default="dashboard",
    show_default=True,
    help="Bundled starter to copy.",
)
@click.pass_obj
def dashboard_create(state: CLIContext, name: str | None, template: str) -> None:
    """Create a dashboard notebook (default: dashboard.py)."""
    from .dashboard.launcher import DEFAULT_NAME, init_dashboard

    notebook = init_dashboard(
        state.project, DEFAULT_NAME if name is None else name, template=template
    )
    click.echo(f"Created dashboard: {notebook}")


@dashboard_command.command("list")
@click.pass_obj
def dashboard_list(state: CLIContext) -> None:
    """List project dashboards."""
    from .dashboard.launcher import list_dashboards

    dashboards = list_dashboards(state.project)
    if not dashboards:
        click.echo("No project dashboards. Use: hiraku dashboard create")
    for name in sorted(dashboards):
        click.echo(name)


@dashboard_command.command("serve")
@click.argument("name", required=False)
@click.option("--leaderboard", "leaderboard_name", help="Initial leaderboard.")
@click.option("--record", "record_id", help="Initial record.")
@click.option("--port", type=click.IntRange(1, 65535), help="Server port.")
@click.option("--no-browser", is_flag=True, help="Do not open a browser window.")
@click.option("--watch", is_flag=True, help="Reload when the notebook changes.")
@click.option("--include-code", is_flag=True, help="Include read-only notebook code.")
@click.pass_obj
def dashboard_serve(state: CLIContext, name: str | None, **options: Any) -> None:
    """Serve a dashboard (default: local or bundled dashboard.py)."""
    from .dashboard.launcher import serve_dashboard

    exit_code = serve_dashboard(state.project, name=name, **options)
    if exit_code:
        raise click.exceptions.Exit(exit_code)


@dashboard_command.command("edit")
@click.argument("name", required=False)
@click.option("--leaderboard", "leaderboard_name", help="Initial leaderboard.")
@click.option("--record", "record_id", help="Initial record.")
@click.option("--port", type=click.IntRange(1, 65535), help="Server port.")
@click.option("--no-browser", is_flag=True, help="Do not open a browser window.")
@click.pass_obj
def dashboard_edit(state: CLIContext, name: str | None, **options: Any) -> None:
    """Edit a dashboard (default: dashboard.py, copied into the project if needed)."""
    from .dashboard.launcher import serve_dashboard

    exit_code = serve_dashboard(state.project, name=name, edit=True, **options)
    if exit_code:
        raise click.exceptions.Exit(exit_code)


if __name__ == "__main__":
    main()
