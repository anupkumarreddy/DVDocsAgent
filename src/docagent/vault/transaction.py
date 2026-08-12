from __future__ import annotations

import difflib
import os
import shutil
from pathlib import Path

from pydantic import Field

from .. import gitops
from ..paths import ensure_within, normalize_repo_path
from ..schemas.evidence import StrictModel


class Preview(StrictModel):
    added: list[str] = Field(default_factory=list)
    modified: list[str] = Field(default_factory=list)
    deleted: list[str] = Field(default_factory=list)
    unified_diff: str = ""


def stage_from_head(vault: Path, staging: Path) -> None:
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    gitops.archive_to(vault, "HEAD", staging)


def _safe_rel(rel: str) -> str:
    return normalize_repo_path(rel)


def write_staged(staging: Path, rel: str, content: bytes) -> None:
    rel = _safe_rel(rel)
    target = ensure_within(staging, staging / rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = _mkstemp(target)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _mkstemp(target: Path) -> tuple[int, str]:
    import tempfile

    return tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))


def delete_staged(staging: Path, rel: str) -> None:
    rel = _safe_rel(rel)
    target = ensure_within(staging, staging / rel)
    if target.exists():
        target.unlink()


def _all_files(root: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    if not root.exists():
        return out
    for path in sorted(root.rglob("*")):
        if (
            not path.is_symlink()
            and path.is_file()
            and ".git" not in path.relative_to(root).parts
        ):
            rel = path.relative_to(root).as_posix()
            out[rel] = path.read_bytes()
    return out


def compute_preview(vault: Path, staging: Path) -> Preview:
    before = _all_files(vault)
    after = _all_files(staging)
    added = sorted(set(after) - set(before))
    deleted = sorted(set(before) - set(after))
    modified = sorted(p for p in set(before) & set(after) if before[p] != after[p])
    diff_parts: list[str] = []
    for rel in added + modified + deleted:
        a_lines = before.get(rel, b"").decode("utf-8", "replace").splitlines(True)
        b_lines = after.get(rel, b"").decode("utf-8", "replace").splitlines(True)
        diff_parts.extend(
            difflib.unified_diff(
                a_lines, b_lines, fromfile=f"a/{rel}", tofile=f"b/{rel}"
            )
        )
    return Preview(
        added=added,
        modified=modified,
        deleted=deleted,
        unified_diff="".join(diff_parts),
    )


def promote(vault: Path, staging: Path, paths: list[str]) -> None:
    for rel in paths:
        rel = _safe_rel(rel)
        target = ensure_within(vault, vault / rel)
        source = ensure_within(staging, staging / rel)
        if source.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = _mkstemp(target)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(source.read_bytes())
                os.replace(tmp, target)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        elif target.exists():
            target.unlink()


def commit_allowlist(vault: Path, paths: list[str], message: str) -> str | None:
    gitops.add_paths(vault, paths)
    if gitops.staged_diff_empty(vault):
        return None
    return gitops.commit(vault, message)


def run_already_committed(vault: Path, run_id: str, source_commit: str) -> bool:
    try:
        message = gitops.last_commit_message(vault)
    except gitops.GitError:
        return False
    return (
        f"Docagent-Run: {run_id}" in message
        and f"Source-Commit: {source_commit}" in message
    )


def restore_vault_paths(vault: Path, paths: list[str]) -> None:
    for rel in paths:
        rel = _safe_rel(rel)
        target = ensure_within(vault, vault / rel)
        try:
            gitops.run_git(vault, "cat-file", "-e", f"HEAD:{rel}")
        except gitops.GitError:
            gitops.run_git(vault, "reset", "--quiet", "HEAD", "--", rel)
            if target.exists() and target.is_file():
                target.unlink()
        else:
            gitops.run_git(vault, "checkout", "HEAD", "--", rel)
