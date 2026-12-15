from hiraku.project import Project
from hiraku.studio.routes.sessions import (
    _session_artifact_file,
    _session_artifact_root,
)


def test_local_project_records_are_filesystem_owned(tmp_path) -> None:
    project = Project.create(tmp_path, install_skill=False, install_mcp=False)
    record = project.vault.create(
        "methods/baseline",
        type="method",
        title="Baseline",
        markdown="# Local record",
    )
    assert project.vault.load(record.id).markdown == "# Local record"
    assert (tmp_path / "hiraku" / "records" / "methods" / "baseline.md").is_file()


def test_session_artifacts_remain_confined_to_worktree(tmp_path) -> None:
    project_root = tmp_path / "project"
    worktree = project_root / ".hiraku" / "studio" / "worktrees" / "session"
    worktree.mkdir(parents=True)
    (worktree / "result.csv").write_text("x\n1\n")
    (worktree / "secret.txt").symlink_to(tmp_path / "outside.txt")
    (tmp_path / "outside.txt").write_text("outside")

    root = _session_artifact_root(str(project_root), str(worktree))
    assert root == worktree.resolve()
    assert _session_artifact_file(root, "result.csv") == root / "result.csv"
    assert _session_artifact_file(root, "secret.txt") is None
    assert _session_artifact_root(str(project_root), str(tmp_path)) is None
