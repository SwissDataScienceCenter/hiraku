"""Run a workflow step outside the harness.

A workflow step is an instruction, its data, and a JSON Schema for the reply. In
harness, a person's agent session answers it through an interrupt. Outside the
harness:

- A `ChatExecutor` answers with one call to an OpenAI-compatible chat API. It
  has no tools, so it suits steps whose data already holds what they need.
- A `CliAgent` runs a coding agent CLI headless (Claude Code by default, Codex,
  or any other) in a working directory. It runs its own loop of reading,
  editing, running and fixing, so it suits design and implementation.

API keys are read from the environment when a call is made. They are never part
of the configuration, so they never reach workflow checkpoints or logs.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SYSTEM_PROMPT = (
    "You carry out one step of a Hiraku research workflow. You run outside any "
    "interactive session and have no tools: rely only on the instruction and the "
    "data in this message, and do not ask questions. Where the instruction tells "
    "you to use tools, run commands, hand the step to a subagent or wait for a "
    "person, do what you can from the data instead. Reply with one JSON object "
    "that matches the response schema, and nothing else. Leave any `agent` field "
    "empty; the workflow fills it in."
)
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class ChatExecutor(BaseModel):
    """An OpenAI-compatible chat completions endpoint that answers a step."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["chat"] = "chat"
    model: str = Field(min_length=1, description="Model name sent to the endpoint.")
    base_url: str = Field(
        min_length=1,
        description="Endpoint base URL, e.g. `https://api.openai.com/v1` or a vLLM "
        "server's `/v1`.",
    )
    api_key_env: str | None = Field(
        default=None,
        min_length=1,
        description="Name of the environment variable that holds the API key. "
        "Omit it for endpoints without authentication.",
    )
    structured_output: Literal["json_schema", "json_object", "none"] = Field(
        default="json_schema",
        description="How to ask the endpoint for JSON: a strict schema, any JSON "
        "object, or only the prompt.",
    )
    temperature: float | None = Field(default=None, ge=0, le=2)
    timeout: float = Field(default=600, gt=0, description="Seconds per call.")
    max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Calls before the step is handed back to the harness.",
    )

    def label(self) -> str:
        return f"chat:{self.model}"


class ExecutorError(Exception):
    """A call failed or its reply could not be read as JSON."""


def chat_messages(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Turn a step's interrupt payload into chat messages."""
    parts = [f"# Instruction\n\n{payload['instruction']}"]
    for key, title in (("feedback", "Feedback"), ("error", "Previous reply")):
        if payload.get(key):
            parts.append(f"# {title}\n\n{payload[key]}")
    parts.append(
        "# Data\n\n```json\n"
        + json.dumps(payload["data"], indent=2, default=str)
        + "\n```"
    )
    parts.append(
        "# Response schema\n\n```json\n"
        + json.dumps(payload["response_schema"], indent=2)
        + "\n```"
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def call_chat(executor: ChatExecutor, payload: dict[str, Any]) -> dict[str, Any]:
    """Answer one step and return the reply as a JSON object.

    Raises:
        ExecutorError: The endpoint failed or did not reply with a JSON object.
    """
    body: dict[str, Any] = {
        "model": executor.model,
        "messages": chat_messages(payload),
    }
    if executor.temperature is not None:
        body["temperature"] = executor.temperature
    if executor.structured_output == "json_schema":
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": re.sub(r"[^A-Za-z0-9_-]", "_", payload["step"])[:64],
                "schema": payload["response_schema"],
            },
        }
    elif executor.structured_output == "json_object":
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if executor.api_key_env:
        key = os.environ.get(executor.api_key_env)
        if not key:
            raise ExecutorError(
                f"Environment variable {executor.api_key_env} is not set"
            )
        headers["Authorization"] = f"Bearer {key}"
    url = executor.base_url.rstrip("/") + "/chat/completions"
    reply = _post_json(url, body, headers, executor.timeout)
    try:
        content = reply["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ExecutorError(f"Unexpected reply from {url}: {reply!r:.500}") from exc
    return parse_json_object(content or "")


def parse_json_object(text: str) -> dict[str, Any]:
    """Read a JSON object from a model reply, allowing a Markdown code fence."""
    stripped = text.strip()
    match = _FENCE.match(stripped)
    if match:
        stripped = match.group(1)
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise ExecutorError(f"The reply is not JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ExecutorError("The reply is not a JSON object")
    return value


def agent_id(executor: ChatExecutor | CliAgent) -> str:
    """A fresh ID for one call, so each call is its own agent in a study."""
    return f"{executor.label()}#{uuid.uuid4().hex[:8]}"


def write_log(directory: Path, step: str, entry: dict[str, Any]) -> Path:
    """Save one call's request and outcome as JSON, for later inspection."""
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    path = directory / f"{stamp}-{step}.json"
    path.write_text(json.dumps(entry, indent=2, default=str), encoding="utf-8")
    return path


def _post_json(
    url: str, body: dict[str, Any], headers: dict[str, str], timeout: float
) -> dict[str, Any]:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise ExecutorError(f"{url} returned HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ExecutorError(f"Calling {url} failed: {exc}") from exc


# Coding agents run headless


CLI_SYSTEM = (
    "You carry out one step of a Hiraku research workflow as a headless coding "
    "agent. Nobody will answer questions: decide on your own. Work only inside the "
    "current directory, which is a Git worktree prepared for this step. {access} "
    "When you are done, end your final message with one JSON object that matches "
    "the response schema, and nothing after it. Leave any `agent` field empty; the "
    "workflow fills it in."
)
WRITE_ACCESS = (
    "You may edit files, run commands and commit with Git on the current branch. "
    "Commit all your changes before you answer."
)
READ_ACCESS = "Read the code as you need, but do not change any file."
# Tools a headless Claude Code may use without asking, by access.
CLAUDE_TOOLS = {
    "read": ["Read", "Glob", "Grep", "LS", "WebSearch", "WebFetch"],
    "write": ["Read", "Glob", "Grep", "LS", "Edit", "MultiEdit", "Write", "Bash"],
}


class CliAgent(BaseModel):
    """A coding agent CLI that answers a step headless in a working directory.

    `claude` runs `claude -p`, `codex` runs `codex exec`. `custom` runs `command`,
    for any other agent CLI (for example OpenCode or Pi on a local model).
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["cli"] = "cli"
    agent: Literal["claude", "codex", "custom"] = Field(
        default="claude", description="Which agent CLI runs the step."
    )
    model: str | None = Field(
        default=None, description="Model name passed to the agent, if any."
    )
    command: list[str] | None = Field(
        default=None,
        description="For `custom`: the argument list. Placeholders `{prompt_file}`, "
        "`{schema_file}`, `{reply_file}`, `{model}` and `{access}` (read or write) "
        "are filled in; the prompt is also sent on standard input. The reply is "
        "read from `{reply_file}` if the agent writes it, otherwise from its output.",
    )
    extra_args: list[str] = Field(
        default_factory=list,
        description="Arguments appended to the `claude` or `codex` command.",
    )
    allowed_tools: list[str] | None = Field(
        default=None,
        description="For `claude`: tools allowed without asking. Defaults depend on "
        "whether the step may write.",
    )
    max_turns: int | None = Field(default=None, ge=1, description="For `claude`.")
    timeout: float = Field(default=3600, gt=0, description="Seconds per run.")
    max_attempts: int = Field(
        default=2,
        ge=1,
        le=10,
        description="Runs before the step is handed back to the harness.",
    )

    @model_validator(mode="after")
    def _custom_needs_command(self) -> CliAgent:
        if self.agent == "custom" and not self.command:
            raise ValueError("A custom agent needs a `command`")
        return self

    def label(self) -> str:
        return f"cli:{self.agent}:{self.model or 'default'}"


def cli_prompt(payload: dict[str, Any], *, write: bool) -> str:
    """The full prompt for a headless agent: rules, then the step's payload."""
    rules = CLI_SYSTEM.format(access=WRITE_ACCESS if write else READ_ACCESS)
    return rules + "\n\n" + chat_messages(payload)[1]["content"]


def cli_command(agent: CliAgent, paths: dict[str, Path], *, write: bool) -> list[str]:
    """The argument list that runs `agent` for one step."""
    if agent.agent == "claude":
        tools = agent.allowed_tools or CLAUDE_TOOLS["write" if write else "read"]
        argv = ["claude", "-p", "--output-format", "json"]
        argv += ["--allowedTools", ",".join(tools)]
        if write:
            argv += ["--permission-mode", "acceptEdits"]
        if agent.model:
            argv += ["--model", agent.model]
        if agent.max_turns:
            argv += ["--max-turns", str(agent.max_turns)]
        return argv + agent.extra_args
    if agent.agent == "codex":
        argv = [
            "codex",
            "exec",
            "--sandbox",
            "workspace-write" if write else "read-only",
        ]
        argv += ["--output-last-message", str(paths["reply_file"])]
        if agent.model:
            argv += ["-m", agent.model]
        return argv + agent.extra_args + ["-"]
    values = {
        "prompt_file": str(paths["prompt_file"]),
        "schema_file": str(paths["schema_file"]),
        "reply_file": str(paths["reply_file"]),
        "model": agent.model or "",
        "access": "write" if write else "read",
    }
    return [part.format(**values) for part in agent.command or []]


def run_cli(
    agent: CliAgent,
    payload: dict[str, Any],
    workdir: Path,
    scratch: Path,
    *,
    write: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run the agent once in `workdir` and return its JSON reply and run details.

    `scratch` receives the prompt, schema and reply files; keep it outside
    `workdir` so the agent's commits do not pick them up.

    Raises:
        ExecutorError: The agent failed, timed out or ended without a JSON object.
    """
    scratch.mkdir(parents=True, exist_ok=True)
    prompt = cli_prompt(payload, write=write)
    paths = {
        "prompt_file": scratch / "prompt.md",
        "schema_file": scratch / "schema.json",
        "reply_file": scratch / "reply.json",
    }
    paths["prompt_file"].write_text(prompt, encoding="utf-8")
    paths["schema_file"].write_text(
        json.dumps(payload["response_schema"], indent=2), encoding="utf-8"
    )
    paths["reply_file"].unlink(missing_ok=True)
    argv = cli_command(agent, paths, write=write)
    details: dict[str, Any] = {"argv": argv, "workdir": str(workdir)}
    try:
        result = _run(argv, prompt, workdir, agent.timeout)
    except FileNotFoundError as exc:
        raise ExecutorError(f"Agent command not found: {argv[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExecutorError(f"The agent did not finish in {agent.timeout} s") from exc
    details.update(
        returncode=result.returncode,
        stdout_tail=result.stdout[-4000:],
        stderr_tail=result.stderr[-4000:],
    )
    if result.returncode != 0:
        raise ExecutorError(
            f"The agent exited with code {result.returncode}: "
            f"{(result.stderr or result.stdout)[-1000:]}"
        )
    text = result.stdout
    if agent.agent == "claude":
        try:
            envelope = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ExecutorError(f"Unexpected output from claude: {exc}") from exc
        details["session_id"] = envelope.get("session_id")
        details["cost_usd"] = envelope.get("total_cost_usd")
        if envelope.get("is_error"):
            raise ExecutorError(f"claude ended with an error: {envelope!r:.1000}")
        text = str(envelope.get("result") or "")
    elif paths["reply_file"].is_file():
        text = paths["reply_file"].read_text(encoding="utf-8")
    return last_json_object(text), details


def last_json_object(text: str) -> dict[str, Any]:
    """The last top-level JSON object in an agent's final message.

    Agents often explain their work before the JSON. The text is scanned from the
    start, skipping over each object found, so an object nested in the answer is
    never taken for the answer itself.
    """
    try:
        return parse_json_object(text)
    except ExecutorError:
        pass
    decoder = json.JSONDecoder()
    found: dict[str, Any] | None = None
    index = text.find("{")
    while index != -1:
        try:
            value, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            index = text.find("{", index + 1)
            continue
        if isinstance(value, dict):
            found = value
        index = text.find("{", end)
    if found is None:
        raise ExecutorError("The agent's final message holds no JSON object")
    return found


def _run(
    argv: list[str], prompt: str, workdir: Path, timeout: float
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        input=prompt,
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
