"""A local web interface to watch workflow sessions and answer what they wait for.

``hiraku serve`` runs this app. It reads the same files and calls the same
functions as the MCP tools: the session index, the event logs and
``hiraku.workflows.langgraph``. It never advances a graph itself: answers and
restarts go to detached runners, so closing the server leaves every study
running.

The server binds to the loopback interface. Requests must name a loopback host
(against DNS rebinding), and requests that change anything must carry the token
that the page receives from the server (against other sites posting to it).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import signal
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Route

from .errors import HirakuError
from .project import Project
from .workflows import sessions
from .workflows.langgraph import (
    resume_workflow,
    start_workflow,
    workflow_details,
    workflow_status,
)

LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")
TOKEN_HEADER = "X-Hiraku-Token"


def _public(entry: dict[str, Any]) -> dict[str, Any]:
    """A session without its full arguments, which may be long."""
    arguments = entry.get("arguments") or {}
    public = {key: value for key, value in entry.items() if key != "arguments"}
    public["task"] = arguments.get("task")
    public["experiment"] = arguments.get("experiment")
    return public


class EventTail:
    """Follow the event logs of every session from their current ends."""

    def __init__(self, project: Project) -> None:
        self.directory = project.root / ".hiraku" / "events"
        self.offsets: dict[Path, int] = {
            path: path.stat().st_size for path in self._paths()
        }

    def _paths(self) -> list[Path]:
        if not self.directory.is_dir():
            return []
        return sorted(self.directory.glob("*.jsonl"))

    def read(self) -> list[dict[str, Any]]:
        """Return the complete lines appended since the last read."""
        found = []
        for path in self._paths():
            offset = self.offsets.get(path, 0)
            size = path.stat().st_size
            if size <= offset:
                continue
            with path.open("rb") as stream:
                stream.seek(offset)
                chunk = stream.read(size - offset)
            # Keep a line that is still being written for the next read.
            complete = chunk[: chunk.rfind(b"\n") + 1]
            self.offsets[path] = offset + len(complete)
            for line in complete.splitlines():
                try:
                    found.append(json.loads(line))
                except ValueError:
                    continue
        return sorted(found, key=lambda event: event.get("at", ""))


def create_app(
    project: Project, *, token: str | None = None, poll: float = 0.5
) -> Starlette:
    """Build the web app for a project; `token` guards every change."""
    token = token or secrets.token_urlsafe(24)

    def page(_: Request) -> Response:
        html = (files("hiraku.resources") / "web" / "index.html").read_text(
            encoding="utf-8"
        )
        meta = (
            f'<meta name="hiraku-token" content="{token}">'
            f'<meta name="hiraku-project" content="{_escape(project.root.name)}">'
        )
        return HTMLResponse(html.replace("<!--hiraku-meta-->", meta, 1))

    def list_sessions(request: Request) -> Response:
        parent = request.query_params.get("parent")
        return JSONResponse(
            [_public(entry) for entry in sessions.sessions(project, parent=parent)]
        )

    def session(request: Request) -> Response:
        session_id = request.path_params["session_id"]
        entry = sessions.load(project, session_id)
        status = workflow_status(session_id, project=project)
        return JSONResponse(
            {
                **(entry or {}),
                **status,
                "children": [
                    _public(child)
                    for child in sessions.sessions(project, parent=session_id)
                ],
                "events": sessions.events(project, session_id)[-500:],
            }
        )

    def pending(_: Request) -> Response:
        items = []
        for entry in sessions.sessions(project):
            if entry.get("status") != "waiting":
                continue
            status = workflow_status(entry["workflow_session_id"], project=project)
            for interrupt in status["interrupts"]:
                items.append(
                    {
                        "workflow_session_id": entry["workflow_session_id"],
                        "workflow_id": entry.get("workflow_id"),
                        "label": entry.get("label"),
                        "parent": entry.get("parent"),
                        "since": entry.get("updated"),
                        "checkpoint_id": status["checkpoint_id"],
                        "interrupt_id": interrupt["id"],
                        "value": interrupt["value"],
                    }
                )
        return JSONResponse(items)

    def events(request: Request) -> Response:
        session_id = request.query_params.get("session")
        limit = int(request.query_params.get("limit", "300"))
        return JSONResponse(sessions.events(project, session_id)[-limit:])

    async def stream(request: Request) -> Response:
        tail = EventTail(project)

        async def lines() -> AsyncIterator[str]:
            yield ": connected\n\n"
            idle = 0.0
            while not await request.is_disconnected():
                found = tail.read()
                for event in found:
                    yield f"data: {json.dumps(event, default=str)}\n\n"
                idle = 0.0 if found else idle + poll
                if idle >= 15:
                    # Keep proxies and the browser from closing a quiet stream.
                    yield ": keep-alive\n\n"
                    idle = 0.0
                await asyncio.sleep(poll)

        return StreamingResponse(
            lines(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def log(request: Request) -> Response:
        session_id = request.path_params["session_id"]
        tail = int(request.query_params.get("tail", "200"))
        path = sessions.log_path(project, session_id)
        if not path.is_file():
            return PlainTextResponse("")
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return PlainTextResponse("\n".join(lines[-tail:]))

    def workflows(_: Request) -> Response:
        return JSONResponse(workflow_details(project=project))

    async def resume(request: Request) -> Response:
        body = await _body(request)
        response = body.get("response")
        if not isinstance(response, dict):
            raise HirakuError("`response` must be a JSON object")
        return JSONResponse(
            resume_workflow(
                request.path_params["session_id"],
                response,
                project=project,
                checkpoint_id=str(body.get("checkpoint_id", "")),
                detach=True,
            )
        )

    async def run(request: Request) -> Response:
        session_id = request.path_params["session_id"]
        status = workflow_status(session_id, project=project)
        if status["status"] in ("running", "completed", "waiting"):
            raise HirakuError(
                f"Session {session_id!r} is {status['status']}; only a failed or "
                "queued session can be run again"
            )
        sessions.spawn(project, session_id)
        sessions.append_event(project, session_id, "session.restarted", by="web")
        return JSONResponse({"workflow_session_id": session_id, "status": "running"})

    async def stop(request: Request) -> Response:
        session_id = request.path_params["session_id"]
        entry = sessions.load(project, session_id) or {}
        if entry.get("status") != "running":
            raise HirakuError(f"Session {session_id!r} is not running")
        if entry.get("host") not in (None, socket.gethostname()):
            raise HirakuError(
                f"Session {session_id!r} runs on {entry['host']}; stop it there"
            )
        pid = entry.get("pid")
        sessions.update(
            project, session_id, status="failed", error="Stopped by a person"
        )
        sessions.append_event(project, session_id, "session.stopped", by="web")
        if isinstance(pid, int):
            # The runner leads its own process group, with its agents.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(pid, signal.SIGTERM)
        return JSONResponse({"workflow_session_id": session_id, "status": "failed"})

    async def start(request: Request) -> Response:
        body = await _body(request)
        arguments = body.get("arguments", {})
        if not isinstance(arguments, dict):
            raise HirakuError("`arguments` must be a JSON object")
        return JSONResponse(
            start_workflow(
                request.path_params["workflow_id"],
                arguments,
                project=project,
                detach=True,
            )
        )

    routes = [
        Route("/", page),
        Route("/api/workflows", workflows),
        Route("/api/workflows/{workflow_id}/sessions", start, methods=["POST"]),
        Route("/api/sessions", list_sessions),
        Route("/api/sessions/{session_id}", session),
        Route("/api/sessions/{session_id}/log", log),
        Route("/api/sessions/{session_id}/resume", resume, methods=["POST"]),
        Route("/api/sessions/{session_id}/run", run, methods=["POST"]),
        Route("/api/sessions/{session_id}/stop", stop, methods=["POST"]),
        Route("/api/pending", pending),
        Route("/api/events", events),
        Route("/api/events/stream", stream),
    ]

    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        host = request.headers.get("host", "").rsplit(":", 1)[0]
        if host not in LOCAL_HOSTS and not host.startswith("[::1]"):
            return PlainTextResponse("Unknown host", status_code=403)
        if request.method != "GET" and not secrets.compare_digest(
            request.headers.get(TOKEN_HEADER, ""), token
        ):
            return PlainTextResponse("Missing or wrong token", status_code=403)
        return await call_next(request)

    return Starlette(
        routes=routes,
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=guard)],
        exception_handlers={HirakuError: _error},
    )


async def _body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as exc:
        raise HirakuError(f"The request is not JSON: {exc}") from exc
    if not isinstance(body, dict):
        raise HirakuError("The request must be a JSON object")
    return body


async def _error(_: Request, exc: Exception) -> Response:
    return JSONResponse({"error": str(exc)}, status_code=400)


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def serve(
    project: Project,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    """Serve the interface until interrupted."""
    import uvicorn

    if host not in LOCAL_HOSTS:
        raise HirakuError("hiraku serve only listens on the loopback interface")
    url = f"http://{'localhost' if host == '127.0.0.1' else host}:{port}/"
    print(f"Hiraku for {project.root} at {url}", flush=True)
    if open_browser:
        import threading
        import webbrowser

        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    uvicorn.run(create_app(project), host=host, port=port, log_level="warning")
