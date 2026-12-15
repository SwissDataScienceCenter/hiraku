import subprocess
from pathlib import Path

import pytest

from hiraku.studio.routes.sessions import _remove_empty_draft_worktree


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _project_with_draft_worktree(tmp_path: Path) -> tuple[Path, Path, str]:
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.invalid")
    (root / ".gitignore").write_text("outputs/\n")
    (root / "README.md").write_text("project\n")
    _git(root, "add", ".gitignore", "README.md")
    _git(root, "commit", "-qm", "initial")

    session_id = "draft-session"
    worktree = root / ".hiraku" / "studio" / "worktrees" / session_id
    worktree.parent.mkdir(parents=True)
    _git(root, "worktree", "add", "-qb", session_id, str(worktree))
    return root, worktree, session_id


def test_clean_abandoned_draft_worktree_is_removed(tmp_path):
    root, worktree, session_id = _project_with_draft_worktree(tmp_path)

    assert _remove_empty_draft_worktree(root, str(worktree), session_id)
    assert not worktree.exists()


@pytest.mark.parametrize(
    "relative_path",
    ["README.md", "new-record.md", "outputs/results.csv"],
)
def test_worktree_with_changes_or_scientific_outputs_is_preserved(
    tmp_path, relative_path
):
    root, worktree, session_id = _project_with_draft_worktree(tmp_path)
    changed = worktree / relative_path
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text("keep this data\n")

    assert not _remove_empty_draft_worktree(root, str(worktree), session_id)
    assert changed.read_text() == "keep this data\n"
    assert worktree.is_dir()


def test_worktree_outside_the_session_owned_path_is_preserved(tmp_path):
    root, worktree, session_id = _project_with_draft_worktree(tmp_path)
    unrelated = tmp_path / "unrelated-worktree"

    assert not _remove_empty_draft_worktree(root, str(unrelated), session_id)
    assert worktree.is_dir()
