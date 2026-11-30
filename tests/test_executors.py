from __future__ import annotations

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
