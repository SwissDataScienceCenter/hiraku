import importlib.util
import threading

from filelock import FileLock
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from hiraku.agents.keeper import (
    _recover_keeper,
    _spawn_keeper,
    session_directory,
    start_keeper,
)
from hiraku.agents.registry import AgentRegistry
from hiraku.agents.store import AgentStore
from hiraku.persistence.database import AgentSession, Base, ProjectRow, SessionCommand


def _store(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'studio.sqlite'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions.begin() as db:
        db.add(ProjectRow(id="project", name="Study", root_path=str(tmp_path)))
        db.add(
            AgentSession(
                id="session",
                project_id="project",
                agent="codex",
                status="active",
                native_session_id="native-1",
                worktree_path=str(tmp_path / "worktree"),
            )
        )
    return sessions, AgentStore(sessions)


def test_idle_keeper_failure_claims_one_native_session_restore(
    tmp_path, monkeypatch
) -> None:
    sessions, store = _store(tmp_path)
    launched = []
    monkeypatch.setattr("hiraku.agents.keeper.keeper_running", lambda _path: False)
    monkeypatch.setattr(
        "hiraku.agents.keeper._spawn_keeper",
        lambda **kwargs: launched.append(kwargs) or object(),
    )
    monkeypatch.setattr("hiraku.agents.keeper._wait_for_keeper", lambda *_args: None)
    registry = AgentRegistry()
    monkeypatch.setattr(registry, "resolve", lambda _agent: ["mock-acp"])

    _recover_keeper(
        store=store,
        database=tmp_path / "studio.sqlite",
        registry=registry,
        root=tmp_path,
        session_id="session",
        agent="codex",
    )

    with sessions() as db:
        session = db.get(AgentSession, "session")
        assert session is not None
        assert session.status == "starting"
        assert session.recovery_attempts == 1
    assert len(launched) == 1
    assert launched[0]["resume"] is True


def test_uncertain_running_command_is_interrupted_without_replay(
    tmp_path, monkeypatch
) -> None:
    sessions, store = _store(tmp_path)
    with sessions.begin() as db:
        db.get(AgentSession, "session").status = "interrupted"
        db.add(
            SessionCommand(
                session_id="session",
                kind="prompt",
                payload={"text": "uncertain"},
                delivery_id="turn-1",
                status="running",
            )
        )
    launched = []
    monkeypatch.setattr("hiraku.agents.keeper.keeper_running", lambda _path: False)
    monkeypatch.setattr(
        "hiraku.agents.keeper._spawn_keeper",
        lambda **kwargs: launched.append(kwargs),
    )
    registry = AgentRegistry()
    _recover_keeper(
        store=store,
        database=tmp_path / "studio.sqlite",
        registry=registry,
        root=tmp_path,
        session_id="session",
        agent="codex",
    )

    assert launched == []
    with sessions() as db:
        command = db.scalar(select(SessionCommand))
        assert command is not None and command.status == "interrupted"


def test_concurrent_keeper_start_claims_only_one_process(tmp_path, monkeypatch) -> None:
    lock_held = threading.Event()
    release_keeper = threading.Event()
    directory = session_directory(tmp_path, "session")

    class Process:
        def poll(self):
            return None

    def spawn(**_kwargs):
        def hold_lock():
            with FileLock(str(directory / "keeper.lock")):
                lock_held.set()
                release_keeper.wait(timeout=5)

        threading.Thread(target=hold_lock, daemon=True).start()
        assert lock_held.wait(timeout=2)
        return Process()

    monkeypatch.setattr("hiraku.agents.keeper._spawn_keeper", spawn)

    try:
        assert start_keeper(
            database=tmp_path / "studio.sqlite",
            root=tmp_path,
            session_id="session",
            agent="codex",
            command=["mock-acp"],
        )
        assert not start_keeper(
            database=tmp_path / "studio.sqlite",
            root=tmp_path,
            session_id="session",
            agent="codex",
            command=["mock-acp"],
        )
    finally:
        release_keeper.set()


def test_keeper_uses_capability_entrypoint_for_session_recovery(tmp_path, monkeypatch):
    captured = {}

    class Process:
        pid = 123

    def spawn(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        return Process()

    monkeypatch.setattr("hiraku.agents.keeper.subprocess.Popen", spawn)
    _spawn_keeper(
        database=tmp_path / "studio.sqlite",
        root=tmp_path,
        session_id="session",
        agent="codex",
        command=["codex-acp"],
        resume=True,
    )

    assert captured["command"][1:4] == [
        "-m",
        "hiraku.agents.session",
        "session-keeper",
    ]
    assert importlib.util.find_spec("hiraku.agents.session") is not None
