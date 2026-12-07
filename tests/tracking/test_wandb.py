from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from hiraku.errors import ValidationError
from hiraku.project import Project
from hiraku.tracking import Leaderboard, WandbBackend


class FakeRun:
    id = "run-1"
    config = {
        "hiraku.record_id": "logistic",
        "hiraku.commit": "a" * 40,
        "hiraku.job_id": "b" * 32,
        "seed": 42,
    }
    summary = {"test/accuracy": 0.95}
    tags = ["baseline", "iris"]
    created_at = "2026-01-01T12:00:00Z"
    url = "https://wandb.test/run-1"
    state = "finished"
    entity = "team"
    project = "iris"
    notes = "baseline"
    metadata = {"python": "3.14"}


class FakeUnattributedRun(FakeRun):
    id = "run-unattributed"
    config = {"seed": 7}


class FakeTimedRun(FakeRun):
    summary = {"test/accuracy": 0.95, "_runtime": 12.5}


class FakeApi:
    def __init__(self, api_key=None):
        self.api_key = api_key

    def runs(self, path):
        assert path == "team/iris"
        return [FakeTimedRun(), FakeUnattributedRun()]


def test_wandb_backend_normalizes_and_filters_runs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "wandb", types.SimpleNamespace(Api=FakeApi))
    backend = WandbBackend("iris", entity="team")
    runs = backend.list_runs(record_id="logistic")
    assert len(runs) == 1
    run = runs[0]
    assert run.job_id == "b" * 32
    assert run.id == "run-1"
    assert run.duration == 12.5
    assert backend.list_runs(include_unattributed=True)[1].duration is None
    assert run.params == {"seed": "42"}
    assert run.metrics == {"test/accuracy": 0.95, "_runtime": 12.5}
    assert run.raw["tags"] == ["baseline", "iris"]
    assert [item.id for item in backend.list_runs()] == ["run-1"]
    assert [item.id for item in backend.list_runs(include_unattributed=True)] == [
        "run-1",
        "run-unattributed",
    ]


def test_wandb_leaderboard_requires_explicit_project(tmp_path: Path) -> None:
    project = Project.create(tmp_path, install_skill=False)
    for source in ({"type": "wandb"}, {"type": "wandb", "project": ""}):
        with pytest.raises(ValidationError, match="Invalid leaderboard"):
            Leaderboard.create(project, "invalid", source)
    assert list(project.leaderboards_dir.iterdir()) == []
