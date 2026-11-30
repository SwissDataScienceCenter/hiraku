"""Run a workflow step outside the harness through an OpenAI-compatible chat API.

A workflow step is an instruction, its data, and a JSON Schema for the reply. In
harness, a person's agent session answers it through an interrupt. A
`ChatExecutor` answers the same step with one model call instead: it has no
tools, so it suits steps whose data already holds everything the step needs,
such as reviews, analysis and summaries.

API keys are read from the environment when a call is made. They are never part
of the configuration, so they never reach workflow checkpoints or logs.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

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


def agent_id(executor: ChatExecutor) -> str:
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
