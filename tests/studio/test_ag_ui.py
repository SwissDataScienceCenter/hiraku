"""AG-UI projection tests over durable ACP event records."""

from __future__ import annotations

import asyncio
import json

from ag_ui.core import (
    ReasoningMessageContentEvent,
    TextMessageContentEvent,
    ToolCallResultEvent,
)

from hiraku.studio.ag_ui import project_batch, project_events


def test_projection_preserves_native_event_payload_and_maps_text_reasoning() -> None:
    events = [
        {
            "id": 10,
            "source": "agent",
            "kind": "agent_message_chunk",
            "payload": {
                "client_id": "run-1",
                "messageId": "assistant-message",
                "content": {"type": "text", "text": "hello"},
                "protocol_version": 1,
            },
        },
        {
            "id": 11,
            "source": "agent",
            "kind": "agent_thought_chunk",
            "payload": {
                "client_id": "run-1",
                "messageId": "reasoning-1",
                "content": {"type": "text", "text": "considering"},
            },
        },
    ]
    projected = project_batch(events, thread_id="thread-1", run_id="run-1")
    assert any(isinstance(event, TextMessageContentEvent) for event in projected)
    assert any(isinstance(event, ReasoningMessageContentEvent) for event in projected)
    native = next(event for event in projected if event.type == "CUSTOM")
    assert native.name == "hiraku.session_event"
    assert {key: native.value[key] for key in events[0]} == events[0]
    assert native.value["payload"]["protocol_version"] == 1


def test_interleaved_messages_keep_ids_and_finish_only_the_matching_run() -> None:
    events = [
        {
            "id": 1,
            "kind": "agent_message_chunk",
            "payload": {
                "client_id": "r1",
                "messageId": "m1",
                "content": {"text": "a"},
            },
        },
        {
            "id": 2,
            "kind": "agent_thought_chunk",
            "payload": {
                "client_id": "r1",
                "messageId": "q1",
                "content": {"text": "b"},
            },
        },
        {
            "id": 3,
            "kind": "agent_message_chunk",
            "payload": {
                "client_id": "r1",
                "messageId": "m1",
                "content": {"text": "c"},
            },
        },
        {"id": 4, "kind": "prompt_complete", "payload": {"client_id": "other"}},
        {"id": 5, "kind": "prompt_complete", "payload": {"client_id": "r1"}},
    ]

    async def source():
        for event in events:
            yield event

    async def collect():
        return [frame async for frame in project_events(source(), "thread-1", "r1")]

    encoded = asyncio.run(collect())
    events_out = [
        json.loads(frame[6:]) for frame in encoded if frame.startswith("data: ")
    ]
    types = [event["type"] for event in events_out]
    assert types.count("TEXT_MESSAGE_START") == 1
    assert types.count("TEXT_MESSAGE_CONTENT") == 2
    assert types.count("TEXT_MESSAGE_END") == 1
    assert types.count("REASONING_MESSAGE_START") == 1
    assert types.count("REASONING_MESSAGE_END") == 1
    assert types.count("RUN_FINISHED") == 1
    assert types[0] == "RUN_STARTED"
    assert events_out[-1]["type"] == "RUN_FINISHED"


def test_subagent_reasoning_uses_same_subagent_id_for_start_content_and_end() -> None:
    async def source():
        yield {
            "id": 1,
            "kind": "agent_thought_chunk",
            "payload": {
                "client_id": "r1",
                "messageId": "reasoning-1",
                "acp_session_id": "child-session-1",
                "root_session_id": "root-session",
                "content": {"text": "checking"},
            },
        }
        yield {"id": 2, "kind": "prompt_complete", "payload": {"client_id": "r1"}}

    async def collect():
        return [frame async for frame in project_events(source(), "thread-1", "r1")]

    encoded = asyncio.run(collect())
    parsed = [json.loads(frame[6:]) for frame in encoded if frame.startswith("data: ")]
    reasoning = [
        event for event in parsed if event["type"].startswith("REASONING_MESSAGE_")
    ]
    assert [event["type"] for event in reasoning] == [
        "REASONING_MESSAGE_START",
        "REASONING_MESSAGE_CONTENT",
        "REASONING_MESSAGE_END",
    ]
    assert {event["subagentRunId"] for event in reasoning} == {"child-session-1"}


def test_subagent_text_uses_same_subagent_id_for_start_content_and_end() -> None:
    async def source():
        yield {
            "id": 1,
            "kind": "agent_message_chunk",
            "payload": {
                "client_id": "r1",
                "messageId": "text-1",
                "acp_session_id": "child-session-1",
                "root_session_id": "root-session",
                "content": {"text": "result"},
            },
        }
        yield {"id": 2, "kind": "prompt_complete", "payload": {"client_id": "r1"}}

    async def collect():
        return [frame async for frame in project_events(source(), "thread-1", "r1")]

    encoded = asyncio.run(collect())
    parsed = [json.loads(frame[6:]) for frame in encoded if frame.startswith("data: ")]
    text_events = [
        event for event in parsed if event["type"].startswith("TEXT_MESSAGE_")
    ]
    assert [event["type"] for event in text_events] == [
        "TEXT_MESSAGE_START",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_END",
    ]
    assert {event["subagentRunId"] for event in text_events} == {"child-session-1"}


def test_text_scope_stays_with_its_first_event_when_later_chunks_differ() -> None:
    async def source():
        yield {
            "id": 1,
            "kind": "agent_message_chunk",
            "payload": {
                "client_id": "r1",
                "messageId": "text-1",
                "content": {"text": "first"},
            },
        }
        yield {
            "id": 2,
            "kind": "agent_message_chunk",
            "payload": {
                "client_id": "r1",
                "messageId": "text-1",
                "acp_session_id": "child-session-1",
                "root_session_id": "root-session",
                "content": {"text": "second"},
            },
        }
        yield {"id": 3, "kind": "prompt_complete", "payload": {"client_id": "r1"}}

    async def collect():
        return [frame async for frame in project_events(source(), "thread-1", "r1")]

    encoded = asyncio.run(collect())
    parsed = [json.loads(frame[6:]) for frame in encoded if frame.startswith("data: ")]
    message_events = [
        event
        for event in parsed
        if event["type"]
        in {"TEXT_MESSAGE_START", "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"}
    ]

    assert [event["type"] for event in message_events] == [
        "TEXT_MESSAGE_START",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_CONTENT",
        "TEXT_MESSAGE_END",
    ]
    assert all("subagentRunId" not in event for event in message_events)


def test_tool_updates_are_not_closed_until_a_terminal_acp_state() -> None:
    base = {
        "id": 20,
        "kind": "tool_call_update",
        "payload": {"client_id": "run-1", "toolCallId": "tc-1", "status": "running"},
    }
    update = project_batch([base], thread_id="thread-1", run_id="run-1")
    assert not any(isinstance(event, ToolCallResultEvent) for event in update)

    finished = project_batch(
        [
            {
                **base,
                "id": 21,
                "payload": {**base["payload"], "status": "failed", "content": "boom"},
            }
        ],
        thread_id="thread-1",
        run_id="run-1",
    )
    result = next(event for event in finished if isinstance(event, ToolCallResultEvent))
    assert result.content == "boom"
    assert result.metadata == {"isError": True}


def test_tool_calls_without_native_parent_use_assistant_ui_current_message() -> None:
    events = [
        {
            "id": 20,
            "kind": "tool_call",
            "payload": {"toolCallId": "tc-1", "title": "search"},
        },
        {
            "id": 21,
            "kind": "tool_call",
            "payload": {"toolCallId": "tc-2", "title": "fetch"},
        },
    ]
    starts = [
        event
        for event in project_batch(events, thread_id="thread-1", run_id="run-1")
        if event.type == "TOOL_CALL_START"
    ]

    assert [event.parent_message_id for event in starts] == [None, None]


def test_tool_call_preserves_native_parent_message_id() -> None:
    projected = project_batch(
        [
            {
                "id": 20,
                "kind": "tool_call",
                "payload": {
                    "toolCallId": "tc-1",
                    "title": "search",
                    "parentMessageId": "assistant-message-1",
                },
            }
        ],
        thread_id="thread-1",
        run_id="run-1",
    )
    start = next(event for event in projected if event.type == "TOOL_CALL_START")

    assert start.parent_message_id == "assistant-message-1"


def test_session_stream_emits_official_run_events() -> None:
    async def source():
        yield {"id": 1, "kind": "prompt_complete", "payload": {"client_id": "run-1"}}

    async def collect():
        return [frame async for frame in project_events(source(), "thread-1", "run-1")]

    import asyncio

    encoded = asyncio.run(collect())
    parsed = [json.loads(frame[6:]) for frame in encoded if frame.startswith("data: ")]
    assert parsed[0]["type"] == "RUN_STARTED"
    assert parsed[-1]["type"] == "RUN_FINISHED"
