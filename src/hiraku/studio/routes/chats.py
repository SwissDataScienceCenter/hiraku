"""Research chat and prompt routes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..api_dependencies import current_user, get_db, require_member
from ..api_events import add_project_event, add_session_event, lock_session_events
from ..api_responses import chat_message_response, chat_response
from ..api_schemas import (
    ChatCreate,
    ChatDraft,
    ChatPrompt,
    ChatStart,
    ChatTitleUpdate,
    SessionConfigOption,
)
from ..database import (
    AgentSession,
    Chat,
    ChatMessage,
    ProjectRow,
    SessionEvent,
    User,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/chats", tags=["chats"])
_EDITOR_ROLES = {"owner", "editor"}


@router.get("")
def list_chats(
    project_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    require_member(project_id, db, user)
    chats = list(
        db.scalars(
            select(Chat)
            .where(
                Chat.project_id == project_id,
                Chat.owner_id == user.id,
                Chat.objective != "",
            )
            .order_by(Chat.updated_at.desc())
        )
    )
    sessions = db.scalars(
        select(AgentSession).where(
            AgentSession.chat_id.in_([chat.id for chat in chats])
        )
    ).all()
    sessions_by_chat: dict[str, list[AgentSession]] = {}
    session_by_id = {session.id: session for session in sessions}
    for session in sessions:
        sessions_by_chat.setdefault(session.chat_id, []).append(session)
    native_children: dict[str, set[tuple[str, str]]] = {}
    pending_permissions: dict[str, set[str]] = {}
    if sessions:
        events = db.scalars(
            select(SessionEvent)
            .where(
                SessionEvent.session_id.in_(session_by_id),
                SessionEvent.kind.in_(
                    [
                        "subagent_update",
                        "permission_request",
                        "permission_response",
                        "elicitation_request",
                        "elicitation_response",
                    ]
                ),
            )
            .order_by(SessionEvent.id)
        )
        for event in events:
            payload = json.loads(event.payload_json)
            if event.kind == "subagent_update":
                parent = session_by_id[event.session_id]
                child_id = payload.get("sessionId")
                if (
                    child_id
                    and payload.get("acp_session_id") == parent.native_session_id
                ):
                    native_children.setdefault(parent.chat_id, set()).add(
                        (parent.id, child_id)
                    )
            elif interaction_id := payload.get("permission_id") or payload.get(
                "elicitation_id"
            ):
                pending = pending_permissions.setdefault(event.session_id, set())
                if event.kind in {"permission_request", "elicitation_request"}:
                    pending.add(interaction_id)
                else:
                    pending.discard(interaction_id)
    return [
        chat_response(
            chat,
            sessions_by_chat.get(chat.id, []),
            len(native_children.get(chat.id, set())),
            pending_permissions,
        )
        for chat in chats
    ]


@router.patch("/{chat_id}")
def update_chat_title(
    project_id: str,
    chat_id: str,
    body: ChatTitleUpdate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_member(project_id, db, user, _EDITOR_ROLES)
    chat = db.get(Chat, chat_id)
    if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Chat not found")
    chat.title = body.title
    chat.updated_at = datetime.now(UTC)
    add_project_event(db, project_id, "chat.updated", {"chat_id": chat_id})
    db.commit()
    return {"title": chat.title}


def _available_agent(project: ProjectRow, agent: str) -> None:
    from ..agents.registry import AgentRegistry

    if AgentRegistry().resolve(agent) is None:
        raise HTTPException(status_code=409, detail="ACP agent is unavailable")
    enabled = {"opencode": True, **json.loads(project.agent_settings_json or "{}")}
    if not enabled.get(agent, False):
        raise HTTPException(status_code=409, detail="ACP agent is disabled")


@router.post("", status_code=202)
def create_chat(
    project_id: str,
    body: ChatCreate,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_member(project_id, db, user, _EDITOR_ROLES)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    _available_agent(project, body.agent)
    chat_id, session_id, message_id = str(uuid4()), str(uuid4()), str(uuid4())
    chat = Chat(
        id=chat_id,
        project_id=project_id,
        owner_id=user.id,
        title=body.title,
        objective=body.objective,
        primary_session_id=session_id,
    )
    session = AgentSession(
        id=session_id,
        project_id=project_id,
        owner_id=user.id,
        chat_id=chat_id,
        agent=body.agent,
        status="queued",
    )
    db.add(chat)
    db.flush()
    db.add_all(
        [
            session,
            ChatMessage(
                id=message_id,
                chat_id=chat_id,
                role="user",
                content=body.objective,
                session_id=session_id,
            ),
        ]
    )
    add_session_event(
        db,
        session_id,
        "user",
        "prompt",
        {"text": body.objective, "client_id": message_id, "message_id": message_id},
    )
    add_project_event(db, project_id, "chat.created", {"chat_id": chat_id})
    db.commit()
    request.app.state.agent_manager.submit(session_id)
    return chat_response(chat, [session])


@router.post("/draft", status_code=202)
def create_chat_draft(
    project_id: str,
    body: ChatDraft,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_member(project_id, db, user, _EDITOR_ROLES)
    project = db.get(ProjectRow, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    _available_agent(project, body.agent)
    chat = Chat(
        id=str(uuid4()),
        project_id=project_id,
        owner_id=user.id,
        title="New chat",
        objective="",
    )
    session = AgentSession(
        id=str(uuid4()),
        project_id=project_id,
        owner_id=user.id,
        chat_id=chat.id,
        agent=body.agent,
        status="queued",
    )
    chat.primary_session_id = session.id
    db.add(chat)
    db.flush()
    db.add(session)
    add_project_event(db, project_id, "chat.created", {"chat_id": chat.id})
    db.commit()
    return chat_response(chat, [session])


@router.post("/{chat_id}/start", status_code=202)
def start_chat_draft(
    project_id: str,
    chat_id: str,
    body: ChatStart,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_member(project_id, db, user, _EDITOR_ROLES)
    chat = db.get(Chat, chat_id)
    if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Chat not found")
    session = db.get(AgentSession, chat.primary_session_id)
    if session:
        lock_session_events(db, session.id)
        db.refresh(session)
        db.refresh(chat)
    if (
        not chat.objective
        and session
        and session.status
        in {
            "queued",
            "starting",
            "active",
        }
    ):
        selections = list(body.config_options)
        if (body.config_id is None) != (body.value is None):
            raise HTTPException(status_code=422, detail="Model selection is incomplete")
        if body.config_id is not None and body.value is not None:
            selections.append(
                SessionConfigOption(config_id=body.config_id, value=body.value)
            )
        if selections and session.status == "active":
            options_json = db.scalar(
                select(SessionEvent.payload_json)
                .where(
                    SessionEvent.session_id == session.id,
                    SessionEvent.kind == "session_config_options",
                )
                .order_by(SessionEvent.id.desc())
                .limit(1)
            )
            options = json.loads(options_json or "{}").get("options", [])
            for selection in selections:
                selected = next(
                    (
                        option
                        for option in options
                        if option.get("id") == selection.config_id
                    ),
                    None,
                )
                choices = selected.get("options", []) if selected else []
                values = {
                    choice.get("value")
                    for item in choices
                    for choice in item.get("options", [item])
                }
                if selection.value not in values:
                    raise HTTPException(
                        status_code=422, detail="Unsupported agent setting"
                    )
        elif selections:
            raise HTTPException(
                status_code=409, detail="Agent configuration is not ready"
            )
        message_id = str(uuid4())
        objective = body.objective
        chat.objective = objective
        chat.title = " ".join(objective.split())[:80] or "New chat"
        chat.updated_at = datetime.now(UTC)
        db.add(
            ChatMessage(
                id=message_id,
                chat_id=chat.id,
                role="user",
                content=objective,
                session_id=session.id,
            )
        )
        for selection in selections:
            add_session_event(
                db,
                session.id,
                "user",
                "config_option",
                {"config_id": selection.config_id, "value": selection.value},
            )
        add_session_event(
            db,
            session.id,
            "user",
            "prompt",
            {
                "text": objective,
                "client_id": message_id,
                "message_id": message_id,
                "attachments": [
                    attachment.model_dump(exclude_none=True)
                    for attachment in body.attachments
                ],
            },
            delivery_id=message_id,
        )
        add_project_event(db, project_id, "chat.started", {"chat_id": chat.id})
        db.commit()
        request.app.state.agent_manager.submit(session.id)
        return chat_response(chat, [session])
    raise HTTPException(status_code=409, detail="Chat draft is not ready")


@router.delete("/{chat_id}/draft", status_code=204)
def discard_chat_draft(
    project_id: str,
    chat_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_member(project_id, db, user, _EDITOR_ROLES)
    chat = db.get(Chat, chat_id)
    if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Chat not found")
    session = db.get(AgentSession, chat.primary_session_id)
    if chat.objective or session is None:
        raise HTTPException(status_code=409, detail="Chat is not a draft")
    if session.status in {"queued", "completed", "failed", "cancelled", "interrupted"}:
        if session.status == "queued":
            session.status = "cancelled"
        db.execute(delete(SessionEvent).where(SessionEvent.session_id == session.id))
        db.delete(session)
        db.delete(chat)
        add_project_event(db, project_id, "chat.deleted", {"chat_id": chat_id})
        db.commit()
        return Response(status_code=204)
    if session.status == "cancel_requested":
        return Response(status_code=204)
    add_session_event(db, session.id, "user", "cancel", {})
    session.status = "cancel_requested"
    db.commit()
    return Response(status_code=204)


@router.get("/{chat_id}/messages")
def list_chat_messages(
    project_id: str,
    chat_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    chat = db.get(Chat, chat_id)
    if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Chat not found")
    require_member(project_id, db, user)
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.chat_id == chat_id)
        .order_by(ChatMessage.created_at, ChatMessage.id)
    )
    return [chat_message_response(row) for row in rows]


@router.delete("/{chat_id}", status_code=204)
def delete_chat(
    project_id: str,
    chat_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    require_member(project_id, db, user, _EDITOR_ROLES)
    chat = db.get(Chat, chat_id)
    if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Chat not found")
    sessions = db.scalars(
        select(AgentSession).where(AgentSession.chat_id == chat_id).with_for_update()
    ).all()
    if any(
        session.status not in {"completed", "failed", "cancelled", "interrupted"}
        for session in sessions
    ):
        raise HTTPException(
            status_code=409,
            detail="Cancel or finish all agent sessions before deleting this chat",
        )
    session_ids = [session.id for session in sessions]
    if session_ids:
        db.execute(delete(SessionEvent).where(SessionEvent.session_id.in_(session_ids)))
    db.execute(delete(AgentSession).where(AgentSession.chat_id == chat_id))
    db.execute(delete(ChatMessage).where(ChatMessage.chat_id == chat_id))
    db.delete(chat)
    add_project_event(db, project_id, "chat.deleted", {"chat_id": chat_id})
    db.commit()
    return Response(status_code=204)


@router.post("/{chat_id}/messages", status_code=202)
def prompt_chat(
    project_id: str,
    chat_id: str,
    body: ChatPrompt,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_member(project_id, db, user, _EDITOR_ROLES)
    chat = db.get(Chat, chat_id)
    if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Chat not found")
    session = db.get(AgentSession, body.session_id or chat.primary_session_id)
    if (
        session is None
        or session.chat_id != chat_id
        or session.owner_id != user.id
        or session.status not in {"queued", "starting", "active"}
    ):
        raise HTTPException(
            status_code=409, detail="Agent session is not active in this chat"
        )
    client_id, message_id = body.client_id or str(uuid4()), str(uuid4())
    if not chat.objective:
        chat.objective = body.text.strip() or f"Review {body.attachments[0].name}"
        title_text = " ".join(chat.objective.split())
        chat.title = (
            title_text[:77].rstrip() + "…" if len(title_text) > 80 else title_text
        )
    event = add_session_event(
        db,
        session.id,
        "user",
        "prompt",
        {
            "text": body.text.strip(),
            "client_id": client_id,
            "message_id": message_id,
            "attachments": [attachment.model_dump() for attachment in body.attachments],
        },
        delivery_id=client_id,
    )
    message_id = json.loads(event.payload_json).get("message_id", message_id)
    if db.get(ChatMessage, message_id) is None:
        db.add(
            ChatMessage(
                id=message_id,
                chat_id=chat_id,
                role="user",
                content=body.text,
                session_id=session.id,
            )
        )
    chat.updated_at = datetime.now(UTC)
    db.commit()
    return {"id": message_id, "status": "queued"}


@router.post("/{chat_id}/retry", status_code=202)
def retry_chat(
    project_id: str,
    chat_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_member(project_id, db, user, _EDITOR_ROLES)
    chat = db.get(Chat, chat_id)
    if chat is None or chat.project_id != project_id or chat.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Chat not found")
    previous = db.get(AgentSession, chat.primary_session_id)
    if previous is None or previous.status != "interrupted":
        raise HTTPException(status_code=409, detail="Chat session is not interrupted")
    prompt = db.scalar(
        select(ChatMessage)
        .where(
            ChatMessage.chat_id == chat_id,
            ChatMessage.session_id == previous.id,
            ChatMessage.role == "user",
        )
        .order_by(ChatMessage.created_at.desc())
    )
    if prompt is None:
        raise HTTPException(
            status_code=409, detail="No user prompt is available to retry"
        )
    previous_prompt = db.scalar(
        select(SessionEvent)
        .where(SessionEvent.session_id == previous.id, SessionEvent.kind == "prompt")
        .order_by(SessionEvent.id.desc())
    )
    previous_payload = (
        json.loads(previous_prompt.payload_json) if previous_prompt else {}
    )
    session_id, message_id = str(uuid4()), str(uuid4())
    replacement = AgentSession(
        id=session_id,
        project_id=project_id,
        owner_id=user.id,
        chat_id=chat_id,
        agent=previous.agent,
        status="queued",
    )
    db.add(replacement)
    db.add(
        ChatMessage(
            id=message_id,
            chat_id=chat_id,
            role="user",
            content=prompt.content,
            session_id=session_id,
        )
    )
    add_session_event(
        db,
        session_id,
        "user",
        "prompt",
        {
            "text": previous_payload.get("text", prompt.content),
            "attachments": previous_payload.get("attachments", []),
            "client_id": message_id,
            "message_id": message_id,
        },
        delivery_id=message_id,
    )
    chat.primary_session_id = session_id
    chat.updated_at = datetime.now(UTC)
    add_project_event(
        db,
        project_id,
        "session.updated",
        {"session_id": session_id, "status": "queued"},
    )
    db.commit()
    request.app.state.agent_manager.submit(session_id)
    return {"session_id": session_id, "status": "queued"}
