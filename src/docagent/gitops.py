from __future__ import annotations

import io
import subprocess
import tarfile
from pathlib import Path

from .paths import PathSafetyError, ensure_within, normalize_repo_path
from .schemas.evidence import StrictModel


class GitError(Exception):
    pass


def run_git(repo: Path, *args: str, input_bytes: bytes | None = None) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_bytes,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise GitError(
            f"git {' '.join(args)} failed in {repo}: "
            f"{proc.stderr.decode('utf-8', 'replace').strip()}"
        )
    return proc.stdout


def run_git_ok(repo: Path, *args: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=False
    )
    return proc.returncode == 0


def is_git_repo(path: Path) -> bool:
    return run_git_ok(path, "rev-parse", "--git-dir")


def rev_parse(repo: Path, ref: str) -> str:
    return run_git(repo, "rev-parse", "--verify", ref).decode().strip()


def head_sha(repo: Path) -> str:
    return rev_parse(repo, "HEAD")


def is_ancestor(repo: Path, old: str, new: str) -> bool:
    return run_git_ok(repo, "merge-base", "--is-ancestor", old, new)


def ls_tree(repo: Path, sha: str) -> list[str]:
    out = run_git(repo, "ls-tree", "-r", "--name-only", "-z", sha)
    return [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]


def show_blob(repo: Path, sha: str, path: str) -> bytes:
    return run_git(repo, "show", f"{sha}:{path}")


def blob_sha(repo: Path, sha: str, path: str) -> str:
    return run_git(repo, "rev-parse", "--verify", f"{sha}:{path}").decode().strip()


class RawChange(StrictModel):
    status: str
    path: str
    old_path: str = ""


def diff_name_status(repo: Path, old: str, new: str) -> list[RawChange]:
    out = run_git(
        repo,
        "diff",
        "--name-status",
        "-z",
        "--find-renames",
        "--find-copies",
        f"{old}..{new}",
    )
    tokens = out.decode("utf-8", "surrogateescape").split("\0")
    changes: list[RawChange] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        code = tok[0]
        if code in ("R", "C"):
            if i + 1 > len(tokens):
                raise GitError(f"malformed name-status stream at token {tok!r}")
            old_path = tokens[i]
            new_path = tokens[i + 1] if i + 1 < len(tokens) else ""
            i += 2
            if not old_path or not new_path:
                raise GitError(f"malformed rename entry at token {tok!r}")
            changes.append(RawChange(status=code, path=new_path, old_path=old_path))
        else:
            if i > len(tokens):
                raise GitError(f"malformed name-status stream at token {tok!r}")
            path = tokens[i] if i < len(tokens) else ""
            i += 1
            if not path:
                raise GitError(f"malformed path entry for status {tok!r}")
            changes.append(RawChange(status=code, path=path))
    return changes


def status_porcelain(repo: Path) -> list[str]:
    out = run_git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    tokens = [t for t in out.decode("utf-8", "surrogateescape").split("\0") if t]
    entries = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        xy = tok[:2]
        path = tok[3:]
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            i += 1
        entries.append(f"{xy} {path}")
    return entries


def add_paths(repo: Path, paths: list[str]) -> None:
    if not paths:
        return
    run_git(repo, "add", "--", *paths)


def commit(repo: Path, message: str) -> str:
    run_git(repo, "commit", "-m", message)
    return head_sha(repo)


def last_commit_message(repo: Path) -> str:
    return run_git(repo, "log", "-1", "--format=%B").decode("utf-8", "replace")


def staged_diff_empty(repo: Path) -> bool:
    return run_git_ok(repo, "diff", "--cached", "--quiet")


def archive_to(repo: Path, ref: str, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["git", "-C", str(repo), "archive", ref],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise GitError(
            f"git archive failed in {repo}: {proc.stderr.decode('utf-8', 'replace')}"
        )
    with tarfile.open(fileobj=io.BytesIO(proc.stdout), mode="r:") as tar:
        for member in tar.getmembers():
            try:
                rel = normalize_repo_path(member.name)
                target = ensure_within(dest, dest / rel)
            except PathSafetyError as exc:
                raise GitError(f"unsafe path in archive: {member.name!r}") from exc
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                continue
            source = tar.extractfile(member)
            if source is None:
                raise GitError(f"could not read archive member: {member.name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read())
