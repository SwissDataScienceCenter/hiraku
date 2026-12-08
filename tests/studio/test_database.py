from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from hiraku.studio.cli import _backfill_sessions
from hiraku.studio.database import (
    AgentSession,
    Base,
    Chat,
    ChatMessage,
    ProjectRow,
    Runner,
    SessionEvent,
    User,
)


def test_backfill_wraps_old_sessions_and_reconstructs_chat_history() -> None:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all(
            [
                User(
                    id="user",
                    issuer="local",
                    subject="user",
                    email="user@example.org",
                    name="Researcher",
                ),
                ProjectRow(id="project", name="Study", created_by="user"),
                Runner(
                    id="runner",
                    project_id="project",
                    owner_id="user",
                    name="Local",
                    token_hash="token",
                ),
                AgentSession(
                    id="session",
                    project_id="project",
                    runner_id="runner",
                    owner_id="user",
                    agent="codex",
                    status="completed",
                ),
                SessionEvent(
                    session_id="session",
                    source="user",
                    kind="prompt",
                    payload_json='{"text":"Compare model variants"}',
                ),
                SessionEvent(
                    session_id="session",
                    source="agent",
                    kind="agent_message_chunk",
                    payload_json='{"messageId":"answer","content":{"text":"The "}}',
                ),
                SessionEvent(
                    session_id="session",
                    source="agent",
                    kind="agent_message_chunk",
                    payload_json=(
                        '{"messageId":"answer","content":{"text":"baseline works."}}'
                    ),
                ),
            ]
        )
        db.commit()

        _backfill_sessions(db)
        db.commit()
        _backfill_sessions(db)
        db.commit()

        chat = db.scalar(select(Chat))
        messages = db.scalars(select(ChatMessage).order_by(ChatMessage.role)).all()
        session = db.get(AgentSession, "session")
        assert chat is not None and chat.primary_session_id == "session"
        assert session is not None and session.chat_id == chat.id
        assert chat.title == "Compare model variants"
        assert sorted((message.role, message.content) for message in messages) == [
            ("assistant", "The baseline works."),
            ("user", "Compare model variants"),
        ]
