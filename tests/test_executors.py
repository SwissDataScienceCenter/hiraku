from __future__ import annotations

import json
from typing import Any

import pytest

from hiraku.workflows import executors
from hiraku.workflows.executors import (
    ChatExecutor,
    ExecutorError,
    call_chat,
    chat_messages,
    parse_json_object,
)

PAYLOAD = {
    "step": "review_result",
    "instruction": "## Review result\n\nJudge the runs.",
    "data": {"runs": [{"run_id": "run-1", "metrics": {"loss": 0.5}}]},
    "response_schema": {"type": "object"},
    "feedback": "Cite the runs.",
}


def _capture(monkeypatch: pytest.MonkeyPatch, content: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def post(url, body, headers, timeout):
        calls.append({"url": url, "body": body, "headers": headers})
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr(executors, "_post_json", post)
    return calls


def test_messages_carry_the_instruction_data_feedback_and_schema() -> None:
    system, user = chat_messages(PAYLOAD)
    assert system["role"] == "system"
    assert "no tools" in system["content"]
    text = user["content"]
    assert "Judge the runs." in text
    assert "Cite the runs." in text
    assert '"run_id": "run-1"' in text
    assert "# Response schema" in text


def test_call_requests_the_schema_and_reads_the_key_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _capture(monkeypatch, '{"decision": "approve"}')
    monkeypatch.setenv("REVIEWER_KEY", "secret")
    executor = ChatExecutor(
        model="m", base_url="http://host/v1/", api_key_env="REVIEWER_KEY"
    )
    assert call_chat(executor, PAYLOAD) == {"decision": "approve"}
    call = calls[0]
    assert call["url"] == "http://host/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer secret"
    assert call["body"]["response_format"]["json_schema"]["name"] == "review_result"
    # The key is read at call time and never part of the configuration.
    assert "secret" not in executor.model_dump_json()


def test_missing_key_is_an_executor_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _capture(monkeypatch, "{}")
    monkeypatch.delenv("REVIEWER_KEY", raising=False)
    executor = ChatExecutor(
        model="m", base_url="http://host/v1", api_key_env="REVIEWER_KEY"
    )
    with pytest.raises(ExecutorError, match="REVIEWER_KEY"):
        call_chat(executor, PAYLOAD)


def test_plain_json_object_mode_and_no_format(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture(monkeypatch, "{}")
    call_chat(
        ChatExecutor(model="m", base_url="http://h", structured_output="json_object"),
        PAYLOAD,
    )
    call_chat(
        ChatExecutor(model="m", base_url="http://h", structured_output="none"),
        PAYLOAD,
    )
    assert calls[0]["body"]["response_format"] == {"type": "json_object"}
    assert "response_format" not in calls[1]["body"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('```\n{"a": 1}\n```', {"a": 1}),
    ],
)
def test_reply_may_be_fenced(text: str, expected: dict[str, Any]) -> None:
    assert parse_json_object(text) == expected


@pytest.mark.parametrize("text", ["not json", "[1, 2]", ""])
def test_reply_must_be_a_json_object(text: str) -> None:
    with pytest.raises(ExecutorError):
        parse_json_object(text)


# Headless coding agents


def _paths(tmp_path) -> dict[str, Any]:
    return {
        "prompt_file": tmp_path / "prompt.md",
        "schema_file": tmp_path / "schema.json",
        "reply_file": tmp_path / "reply.json",
    }


def test_claude_reads_by_default_and_writes_only_where_allowed(tmp_path) -> None:
    from hiraku.workflows.executors import CliAgent, cli_command

    agent = CliAgent(model="sonnet", max_turns=30)
    read = cli_command(agent, _paths(tmp_path), write=False)
    write = cli_command(agent, _paths(tmp_path), write=True)
    assert read[:4] == ["claude", "-p", "--output-format", "json"]
    assert "Bash" not in read[read.index("--allowedTools") + 1]
    assert "--permission-mode" not in read
    assert "Bash" in write[write.index("--allowedTools") + 1]
    assert write[write.index("--permission-mode") + 1] == "acceptEdits"
    assert write[write.index("--model") + 1] == "sonnet"
    assert write[write.index("--max-turns") + 1] == "30"


def test_codex_uses_its_sandbox_and_writes_the_reply_to_a_file(tmp_path) -> None:
    from hiraku.workflows.executors import CliAgent, cli_command

    agent = CliAgent(agent="codex", model="gpt-x")
    read = cli_command(agent, _paths(tmp_path), write=False)
    write = cli_command(agent, _paths(tmp_path), write=True)
    assert read[read.index("--sandbox") + 1] == "read-only"
    assert write[write.index("--sandbox") + 1] == "workspace-write"
    assert str(tmp_path / "reply.json") in write
    assert write[-1] == "-"


def test_a_custom_command_fills_its_placeholders(tmp_path) -> None:
    from hiraku.workflows.executors import CliAgent, cli_command

    agent = CliAgent(
        agent="custom",
        model="qwen",
        command=["run", "{model}", "{reply_file}", "{access}"],
    )
    assert cli_command(agent, _paths(tmp_path), write=True) == [
        "run",
        "qwen",
        str(tmp_path / "reply.json"),
        "write",
    ]
    with pytest.raises(ValueError, match="needs a `command`"):
        CliAgent(agent="custom")


def test_a_claude_reply_is_read_from_its_json_envelope(monkeypatch, tmp_path) -> None:
    import subprocess

    from hiraku.workflows.executors import CliAgent, run_cli

    envelope = {
        "type": "result",
        "is_error": False,
        "result": 'I committed it.\n{"commit": "abc", "nested": {"a": 1}}',
        "session_id": "s-1",
        "total_cost_usd": 0.1,
    }

    def run(argv, prompt, workdir, timeout):
        assert "Work only inside the current directory" in prompt
        return subprocess.CompletedProcess(argv, 0, json.dumps(envelope), "")

    monkeypatch.setattr(executors, "_run", run)
    reply, details = run_cli(
        CliAgent(), PAYLOAD, tmp_path, tmp_path / "scratch", write=True
    )
    assert reply == {"commit": "abc", "nested": {"a": 1}}
    assert details["session_id"] == "s-1"


def test_an_agent_that_fails_is_an_executor_error(monkeypatch, tmp_path) -> None:
    import subprocess

    from hiraku.workflows.executors import CliAgent, run_cli

    def run(argv, prompt, workdir, timeout):
        return subprocess.CompletedProcess(argv, 1, "", "boom")

    monkeypatch.setattr(executors, "_run", run)
    with pytest.raises(ExecutorError, match="exited with code 1: boom"):
        run_cli(CliAgent(), PAYLOAD, tmp_path, tmp_path / "s", write=False)


def test_the_last_top_level_object_is_the_answer() -> None:
    from hiraku.workflows.executors import last_json_object

    text = 'First {"draft": 1}.\nFinal:\n{"answer": {"inner": [1, {"x": 2}]}}'
    assert last_json_object(text) == {"answer": {"inner": [1, {"x": 2}]}}
