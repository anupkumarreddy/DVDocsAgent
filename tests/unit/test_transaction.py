from pathlib import Path

from docagent import gitops
from docagent.vault.transaction import (
    compute_preview,
    restore_vault_paths,
    run_already_committed,
)


def _git(repo: Path, *args: str) -> None:
    gitops.run_git(repo, *args)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "vault"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "tracked.md").write_text("before\n", encoding="utf-8")
    _git(repo, "add", "tracked.md")
    _git(repo, "commit", "-m", "initial")
    return repo


def test_preview_does_not_follow_symlinks(tmp_path: Path):
    vault = tmp_path / "vault"
    staging = tmp_path / "staging"
    vault.mkdir()
    staging.mkdir()
    secret = tmp_path / "outside-secret.txt"
    secret.write_text("must not appear in a preview\n", encoding="utf-8")
    (vault / "linked.md").symlink_to(secret)

    preview = compute_preview(vault, staging)

    assert "must not appear" not in preview.unified_diff
    assert "linked.md" not in preview.deleted


def test_restore_handles_tracked_and_new_paths(tmp_path: Path):
    vault = _repo(tmp_path)
    (vault / "tracked.md").write_text("after\n", encoding="utf-8")
    (vault / "new.md").write_text("new\n", encoding="utf-8")
    _git(vault, "add", "tracked.md", "new.md")

    restore_vault_paths(vault, ["tracked.md", "new.md"])

    assert (vault / "tracked.md").read_text(encoding="utf-8") == "before\n"
    assert not (vault / "new.md").exists()
    assert not gitops.status_porcelain(vault)


def test_committed_run_requires_matching_source_commit(tmp_path: Path):
    vault = _repo(tmp_path)
    run_id = "run-123"
    source_commit = "a" * 40
    _git(
        vault,
        "commit",
        "--allow-empty",
        "-m",
        f"docs: sync\n\nDocagent-Run: {run_id}\nSource-Commit: {source_commit}",
    )

    assert run_already_committed(vault, run_id, source_commit)
    assert not run_already_committed(vault, run_id, "b" * 40)
