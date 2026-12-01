"""Operate graphs deployed on a LangGraph Agent Server."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from langgraph_sdk import get_client
from pydantic import BaseModel, ConfigDict, Field
from pydantic_core import to_jsonable_python

from ..errors import WorkflowError


class GraphStart(BaseModel):
    """Inputs for starting a graph deployed on LangGraph Agent Server."""

    model_config = ConfigDict(extra="forbid")

    graph_id: str = Field(description="Assistant or graph ID from graph_list.")
    inputs: dict[str, Any] = Field(description="Input object required by this graph.")
    mode: Literal["wait", "background"] = "wait"
    wait_seconds: float = Field(default=20, ge=1, le=120)


class GraphSchema(BaseModel):
    """Identify a server graph whose schemas should be inspected."""

    model_config = ConfigDict(extra="forbid")

    graph_id: str = Field(description="Assistant or graph ID from graph_list.")


class GraphThread(BaseModel):
    """Identify a LangGraph Agent Server thread."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str = Field(description="Thread ID returned by graph_start.")


class GraphResume(GraphThread):
    """Resume an interrupted server graph run."""

    graph_id: str = Field(description="Graph ID used to start the run.")
    response: Any = Field(description="Response to the graph interrupt.")
    interrupt_id: str | None = Field(
        default=None, description="Specific pending interrupt ID."
    )
    mode: Literal["wait", "background"] = "background"
    wait_seconds: float = Field(default=20, ge=1, le=120)


class GraphWatch(GraphThread):
    """Read a bounded batch of live events from an existing run."""

    run_id: str
    wait_seconds: float = Field(default=15, ge=1, le=60)
    max_events: int = Field(default=20, ge=1, le=100)
    last_event_id: str | None = None


class GraphCancel(GraphThread):
    """Identify a server graph run to interrupt."""

    run_id: str = Field(description="Run ID returned by graph_start or graph_status.")


class GraphFeedback(BaseModel):
    """Store feedback in the Agent Server shared store."""

    model_config = ConfigDict(extra="forbid")

    namespace: list[str] = Field(min_length=1, description="Shared-store namespace.")
    key: str = Field(description="Unique key for this feedback item.")
    value: dict[str, Any] = Field(description="Feedback object to persist.")


def graph_client(*, timeout: float | None = None) -> Any:
    """Create a client for the configured LangGraph Agent Server."""
    import os

    options = {} if timeout is None else {"timeout": timeout}
    return get_client(
        url=os.getenv("HIRAKU_GRAPH_URL", "http://127.0.0.1:2024"),
        **options,
    )


async def graph_list() -> list[dict[str, Any]]:
    return await graph_client().assistants.search()


async def graph_schema(request: GraphSchema) -> dict[str, Any]:
    client = graph_client()
    try:
        assistants = await client.assistants.search(graph_id=request.graph_id, limit=1)
        assistant_id = assistants[0]["assistant_id"] if assistants else request.graph_id
        result = await client.assistants.get_schemas(assistant_id)
    except Exception as exc:
        raise WorkflowError(
            f"Cannot retrieve schema for graph {request.graph_id!r}: {exc}"
        ) from exc
    return to_jsonable_python(result, fallback=dict)


async def _run_result(
    client: Any,
    thread_id: str,
    run: dict[str, Any],
    *,
    mode: str,
    wait_seconds: float,
) -> dict[str, Any]:
    """Never lose accepted run identifiers when a read or wait fails."""
    result = {
        "thread_id": thread_id,
        "run_id": run["run_id"],
        "status": run["status"],
        "wait_timed_out": False,
    }
    if mode == "background":
        result["message"] = "Run accepted; inspect status or watch this run."
        return result
    try:
        async with asyncio.timeout(wait_seconds):
            await client.runs.join(thread_id, run["run_id"])
    except TimeoutError:
        result["wait_timed_out"] = True
    except Exception as exc:
        result["wait_error"] = str(exc)
    try:
        status = await graph_status(GraphThread(thread_id=thread_id))
        result.update(status)
        if result["status"] in {"waiting_for_input", "completed", "error"}:
            result["state"] = await graph_state(GraphThread(thread_id=thread_id))
    except Exception as exc:
        result["inspection_error"] = str(exc)
    if result["status"] == "waiting_for_input":
        result["message"] = (
            "Present the complete pending interrupt payload to the scientist. "
            "Discuss it and resume this same thread only after explicit input."
        )
    elif result["wait_timed_out"]:
        result["message"] = (
            "Wait expired; the run may still be active. Inspect the same run."
        )
    return result


async def graph_start(request: GraphStart) -> dict[str, Any]:
    client = graph_client()
    thread = await client.threads.create(metadata={"graph_id": request.graph_id})
    run = await client.runs.create(
        thread_id=thread["thread_id"],
        assistant_id=request.graph_id,
        input=request.inputs,
        multitask_strategy="reject",
        config={"recursion_limit": 100},
        stream_mode=["updates", "custom"],
        stream_subgraphs=True,
        stream_resumable=True,
    )
    return await _run_result(
        client,
        thread["thread_id"],
        run,
        mode=request.mode,
        wait_seconds=request.wait_seconds,
    )


async def graph_status(request: GraphThread) -> dict[str, Any]:
    client = graph_client(timeout=5.0)
    threads, runs = await asyncio.gather(
        client.threads.search(
            ids=[request.thread_id],
            limit=1,
            select=["thread_id", "status", "interrupts"],
        ),
        client.runs.list(
            request.thread_id,
            limit=5,
            select=[
                "run_id",
                "thread_id",
                "assistant_id",
                "created_at",
                "updated_at",
                "status",
                "cancel_reason",
            ],
        ),
    )
    if not threads:
        raise WorkflowError(f"LangGraph thread {request.thread_id!r} was not found")

    thread = threads[0]
    thread_status = thread.get("status", "unknown")
    interrupts = [
        {
            "id": interrupt.get("id"),
            "summary": _interrupt_summary(interrupt.get("value")),
            "value": interrupt.get("value"),
        }
        for task_interrupts in (thread.get("interrupts") or {}).values()
        for interrupt in task_interrupts
    ]
    latest_run_status = runs[0].get("status") if runs else None
    if thread_status == "busy" or latest_run_status in {"pending", "running"}:
        status = "running"
    elif interrupts:
        status = "waiting_for_input"
    elif thread_status == "interrupted":
        status = "interrupted"
    elif latest_run_status in {"error", "timeout"}:
        status = "error"
    elif latest_run_status in {"success", "completed"}:
        status = "completed"
    else:
        status = latest_run_status or thread_status

    return {
        "thread_id": request.thread_id,
        "status": status,
        "thread_status": thread_status,
        "run_status": latest_run_status,
        "pending_interrupts": interrupts,
        "runs": to_jsonable_python(runs),
    }


def _interrupt_summary(value: Any) -> str | None:
    """Extract a short human-readable label from an interrupt payload."""
    if not isinstance(value, dict):
        return None
    for key in ("message", "instruction", "question", "title", "step"):
        summary = value.get(key)
        if isinstance(summary, str) and summary.strip():
            return summary.strip()[:240]
    return None


async def graph_state(request: GraphThread) -> dict[str, Any]:
    result = await graph_client().threads.get_state(request.thread_id, subgraphs=True)
    return to_jsonable_python(result, fallback=dict)


async def graph_resume(request: GraphResume) -> dict[str, Any]:
    status = await graph_status(GraphThread(thread_id=request.thread_id))
    pending = status["pending_interrupts"]
    if status["status"] != "waiting_for_input" or not pending:
        raise WorkflowError("Thread has no pending human-input interrupt")
    interrupt_id = request.interrupt_id
    if interrupt_id is None and len(pending) != 1:
        raise WorkflowError("Multiple interrupts are pending; specify interrupt_id")
    if interrupt_id is not None and interrupt_id not in {i["id"] for i in pending}:
        raise WorkflowError("Interrupt ID is not pending")
    response = (
        request.response if interrupt_id is None else {interrupt_id: request.response}
    )
    client = graph_client()
    run = await client.runs.create(
        thread_id=request.thread_id,
        assistant_id=request.graph_id,
        command={"resume": response},
        multitask_strategy="reject",
        config={"recursion_limit": 100},
        stream_mode=["updates", "custom"],
        stream_subgraphs=True,
        stream_resumable=True,
    )
    return await _run_result(
        client,
        request.thread_id,
        run,
        mode=request.mode,
        wait_seconds=request.wait_seconds,
    )


async def graph_watch(request: GraphWatch) -> dict[str, Any]:
    """Return a bounded event batch without canceling the background run."""
    client = graph_client()
    events = []
    cursor = request.last_event_id
    timed_out = False
    stream_error = None
    from contextlib import aclosing

    try:
        async with asyncio.timeout(request.wait_seconds):
            async with aclosing(
                client.runs.join_stream(
                    request.thread_id,
                    request.run_id,
                    stream_mode=["updates", "custom"],
                    cancel_on_disconnect=False,
                    last_event_id=cursor,
                )
            ) as stream:
                async for part in stream:
                    events.append(
                        {"event": part.event, "data": to_jsonable_python(part.data)}
                    )
                    cursor = getattr(part, "id", None) or cursor
                    if len(events) >= request.max_events:
                        break
    except TimeoutError:
        timed_out = True
    except Exception as exc:
        stream_error = str(exc)
    result = {
        "thread_id": request.thread_id,
        "run_id": request.run_id,
        "events": events,
        "last_event_id": cursor,
        "wait_timed_out": timed_out,
    }
    if stream_error:
        result["stream_error"] = stream_error
    try:
        result["status"] = await graph_status(GraphThread(thread_id=request.thread_id))
    except Exception as exc:
        result["inspection_error"] = str(exc)
    return result


async def graph_cancel(request: GraphCancel) -> dict[str, Any]:
    await graph_client().runs.cancel(
        request.thread_id, request.run_id, action="interrupt"
    )
    return {"thread_id": request.thread_id, "run_id": request.run_id}


async def graph_feedback(request: GraphFeedback) -> dict[str, Any]:
    await graph_client().store.put_item(
        tuple(request.namespace), request.key, request.value
    )
    return {
        "namespace": request.namespace,
        "key": request.key,
        "stored": True,
        "consumed": "unknown",
    }
