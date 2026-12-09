import subprocess

import pytest
from fastapi import HTTPException

from hiraku.studio.agents.session import _session_worktree
from hiraku.studio.routes.sessions import (
    _session_diff_base,
    _session_diff_lines,
    _session_diff_paths,
)


def test_session_diff_includes_agent_commits_and_untracked_files(tmp_path) -> None:
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "test@example.org"],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True
    )
    source = tmp_path / "train.py"
    source.write_text("print('baseline')\n")
    (tmp_path / "hiraku.yml").write_text("hiraku_dir: hiraku\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-m", "init"],
        check=True,
        capture_output=True,
    )
    worktree = _session_worktree(tmp_path, "session-1")

    (worktree / "train.py").write_text("print('agent update')\n")
    subprocess.run(["git", "-C", str(worktree), "add", "train.py"], check=True)
    subprocess.run(
        ["git", "-C", str(worktree), "commit", "-m", "update training"],
        check=True,
        capture_output=True,
    )
    (worktree / "notes.md").write_text("New finding\n")

    base = _session_diff_base(tmp_path, worktree)

    assert base is not None
    assert _session_diff_paths(worktree, base) == ["notes.md", "train.py"]
    diff = _session_diff_lines(base, worktree, "train.py")
    assert diff["additions"] == diff["deletions"] == 1
    assert [line["kind"] for line in diff["lines"]] == ["removed", "added"]
    with pytest.raises(HTTPException) as error:
        _session_diff_lines(base, worktree, "../outside.txt")
    assert error.value.detail == "Changed file not found"
