"""Lossless projection of durable Hiraku events onto AG-UI events."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Mapping
from typing import Any

from ag_ui.core import (
    CustomEvent,
    ReasoningMessageContentEvent,
    ReasoningMessageEndEvent,
    ReasoningMessageStartEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    SubagentStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder


def _text(payload: Mapping[str, Any]) -> str:
    content = payload.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, Mapping):
        return str(content.get("text", ""))
    if isinstance(content, list):
        return "".join(
            str(part.get("text", "")) for part in content if isinstance(part, Mapping)
        )
    return str(payload.get("text", ""))


def _raw_event(event: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the persisted event available when standard events cannot express it."""
    return {
        "id": event.get("id"),
        "source": event.get("source"),
        "kind": event.get("kind"),
        "payload": event.get("payload", {}),
        "created_at": event.get("created_at"),
    }


def _subagent_run_id(payload: Mapping[str, Any]) -> str | None:
    native_session_id = payload.get("acp_session_id")
    if native_session_id and native_session_id != payload.get("root_session_id"):
        return str(native_session_id)
    return None


def project_event(
    event: Mapping[str, Any],
    *,
    thread_id: str,
    run_id: str,
    message_subagent_run_id: str | None = None,
    use_message_subagent_run_id: bool = False,
) -> list[Any]:
    """Map one persisted event to zero or more official AG-UI event models.

    The custom event is emitted for every source event to retain ACP fields,
    identifiers, permissions, attachments, and extension data losslessly.
    """
    payload = event.get("payload")
    payload = payload if isinstance(payload, Mapping) else {}
    kind = str(event.get("kind", "unknown"))
    subagent_run_id = _subagent_run_id(payload)
    common = {"subagent_run_id": subagent_run_id} if subagent_run_id else {}
    message_subagent = (
        message_subagent_run_id if use_message_subagent_run_id else subagent_run_id
    )
    message_common = {"subagent_run_id": message_subagent} if message_subagent else {}
    result: list[Any] = [
        CustomEvent(
            name="hiraku.session_event",
            value=_raw_event(event),
            metadata={"threadId": thread_id, "runId": run_id},
            **common,
        )
    ]

    if payload.get("client_id") not in (None, run_id):
        return result

    message_id = str(
        payload.get("messageId") or payload.get("message_id") or event.get("id")
    )
    if kind == "agent_message_chunk":
        result.append(
            TextMessageContentEvent(
                message_id=message_id, delta=_text(payload), **message_common
            )
        )
    elif kind == "agent_thought_chunk":
        result.append(
            ReasoningMessageContentEvent(
                message_id=message_id, delta=_text(payload), **message_common
            )
        )
    elif kind in {"tool_call", "tool_call_update"}:
        tool_call = payload.get("toolCall") or payload.get("tool_call") or {}
        tool_call = tool_call if isinstance(tool_call, Mapping) else {}
        call_id = str(
            payload.get("toolCallId") or tool_call.get("toolCallId") or message_id
        )
        if kind == "tool_call":
            parent_message_id = (
                payload.get("parentMessageId")
                or payload.get("parent_message_id")
                or tool_call.get("parentMessageId")
                or tool_call.get("parent_message_id")
            )
            result.append(
                ToolCallStartEvent(
                    tool_call_id=call_id,
                    tool_call_name=str(
                        payload.get("title") or tool_call.get("title") or "tool"
                    ),
                    parent_message_id=(
                        str(parent_message_id) if parent_message_id else None
                    ),
                    **common,
                )
            )
            raw_input = payload.get("rawInput", tool_call.get("rawInput"))
            if raw_input is not None:
                import json

                result.append(
                    ToolCallArgsEvent(
                        tool_call_id=call_id,
                        delta=json.dumps(raw_input, ensure_ascii=False),
                        **common,
                    )
                )
        else:
            raw_input = payload.get("rawInput", tool_call.get("rawInput"))
            if raw_input is not None:
                import json

                result.append(
                    ToolCallArgsEvent(
                        tool_call_id=call_id,
                        delta=json.dumps(raw_input, ensure_ascii=False),
                        **common,
                    )
                )
            status = str(payload.get("status") or tool_call.get("status") or "")
            if status.lower() not in {"completed", "failed", "cancelled", "rejected"}:
                return result
            terminal_content = payload.get("content") or tool_call.get("content") or ""
            result.extend(
                [
                    ToolCallEndEvent(tool_call_id=call_id, **common),
                    ToolCallResultEvent(
                        message_id=f"{call_id}:result",
                        tool_call_id=call_id,
                        content=str(terminal_content),
                        metadata={"isError": status.lower() in {"failed", "rejected"}},
                        **common,
                    ),
                ]
            )
    elif kind == "subagent_update" and payload.get("sessionId"):
        result.append(
            SubagentStartedEvent(
                subagent_run_id=str(payload["sessionId"]),
                name=str(
                    payload.get("title") or payload.get("description") or "ACP subagent"
                ),
                description=str(payload.get("description") or ""),
                parent_tool_call_id=(
                    str(payload["toolCallId"]) if payload.get("toolCallId") else None
                ),
            )
        )
    return result


async def project_events(
    events: AsyncIterator[Mapping[str, Any]],
    thread_id: str,
    run_id: str,
    *,
    include_run_lifecycle: bool = True,
    include_run_started: bool = True,
) -> AsyncIterator[str]:
    """Encode a durable event cursor as an AG-UI SSE stream."""
    encoder = EventEncoder()
    if include_run_lifecycle and include_run_started:
        yield encoder.encode(RunStartedEvent(thread_id=thread_id, run_id=run_id))
    text_messages: dict[str, str | None] = {}
    reasoning_messages: dict[str, str | None] = {}
    async for event in events:
        if event.get("_heartbeat") is True:
            yield ": keep-alive\n\n"
            continue
        payload = event.get("payload")
        payload = payload if isinstance(payload, Mapping) else {}
        kind = event.get("kind")
        message_id = str(
            payload.get("messageId") or payload.get("message_id") or event.get("id")
        )
        subagent_run_id = _subagent_run_id(payload)
        if kind == "agent_message_chunk" and message_id not in text_messages:
            text_messages[message_id] = subagent_run_id
            yield encoder.encode(
                TextMessageStartEvent(
                    message_id=message_id,
                    role="assistant",
                    **({"subagent_run_id": subagent_run_id} if subagent_run_id else {}),
                )
            )
        elif kind == "agent_thought_chunk" and message_id not in reasoning_messages:
            reasoning_messages[message_id] = subagent_run_id
            yield encoder.encode(
                ReasoningMessageStartEvent(
                    message_id=message_id,
                    **({"subagent_run_id": subagent_run_id} if subagent_run_id else {}),
                )
            )
        is_text_message = kind == "agent_message_chunk"
        is_reasoning_message = kind == "agent_thought_chunk"
        message_scope = text_messages if is_text_message else reasoning_messages
        for projected in project_event(
            event,
            thread_id=thread_id,
            run_id=run_id,
            message_subagent_run_id=message_scope.get(message_id),
            use_message_subagent_run_id=(is_text_message or is_reasoning_message)
            and message_id in message_scope,
        ):
            yield encoder.encode(projected)
        if (
            kind in {"prompt_complete", "error"}
            and isinstance(payload, Mapping)
            and payload.get("client_id") == run_id
        ):
            for open_message, subagent_run_id in text_messages.items():
                yield encoder.encode(
                    TextMessageEndEvent(
                        message_id=open_message,
                        **(
                            {"subagent_run_id": subagent_run_id}
                            if subagent_run_id
                            else {}
                        ),
                    )
                )
            for open_message, subagent_run_id in reasoning_messages.items():
                yield encoder.encode(
                    ReasoningMessageEndEvent(
                        message_id=open_message,
                        **(
                            {"subagent_run_id": subagent_run_id}
                            if subagent_run_id
                            else {}
                        ),
                    )
                )
            if include_run_lifecycle and kind == "error":
                yield encoder.encode(
                    RunErrorEvent(message=str(payload.get("message") or "Agent failed"))
                )
            elif include_run_lifecycle:
                yield encoder.encode(
                    RunFinishedEvent(thread_id=thread_id, run_id=run_id)
                )
            return


def project_batch(
    events: Iterable[Mapping[str, Any]], *, thread_id: str, run_id: str
) -> list[Any]:
    """Synchronous helper used by deterministic projection tests."""
    return [
        projected
        for event in events
        for projected in project_event(event, thread_id=thread_id, run_id=run_id)
    ]
