import io
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from docagent import gitops


def git(repo: Path, *args: str):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "src"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.email", "t@t.t")
    git(repo, "config", "user.name", "t")
    (repo / "a file with spaces.sv").write_text("class a; endclass\n")
    (repo / "b.sv").write_text("class b; endclass\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "one")
    return repo


def test_diff_name_status_spaces_and_newline(repo: Path):
    weird = repo / "c\nnewline.sv"
    weird.write_text("class c; endclass\n")
    (repo / "b.sv").write_text("class b2; endclass\n")
    (repo / "a file with spaces.sv").unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "two")
    old = gitops.rev_parse(repo, "HEAD~1")
    new = gitops.rev_parse(repo, "HEAD")
    changes = gitops.diff_name_status(repo, old, new)
    by_path = {c.path: c for c in changes}
    assert "c\nnewline.sv" in by_path
    assert by_path["c\nnewline.sv"].status == "A"
    assert by_path["b.sv"].status == "M"
    assert by_path["a file with spaces.sv"].status == "D"


def test_rename_detection(repo: Path):
    git(repo, "mv", "b.sv", "b_renamed.sv")
    git(repo, "commit", "-m", "rename")
    changes = gitops.diff_name_status(
        repo, gitops.rev_parse(repo, "HEAD~1"), gitops.rev_parse(repo, "HEAD")
    )
    renames = [c for c in changes if c.status == "R"]
    assert renames and renames[0].old_path == "b.sv"
    assert renames[0].path == "b_renamed.sv"


def test_force_push_detection(repo: Path):
    first = gitops.rev_parse(repo, "HEAD")
    (repo / "b.sv").write_text("class b3; endclass\n")
    git(repo, "commit", "-am", "two")
    second = gitops.rev_parse(repo, "HEAD")
    assert gitops.is_ancestor(repo, first, second)
    git(repo, "reset", "--hard", "HEAD~1")
    (repo / "b.sv").write_text("class b4; endclass\n")
    git(repo, "commit", "-am", "rewritten")
    rewritten = gitops.rev_parse(repo, "HEAD")
    assert not gitops.is_ancestor(repo, second, rewritten)


def test_ls_tree_and_blob(repo: Path):
    head = gitops.rev_parse(repo, "HEAD")
    paths = gitops.ls_tree(repo, head)
    assert "a file with spaces.sv" in paths
    blob = gitops.show_blob(repo, head, "b.sv")
    assert blob == b"class b; endclass\n"
    assert gitops.blob_sha(repo, head, "b.sv")


def test_archive_rejects_path_traversal(tmp_path: Path, monkeypatch):
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as archive:
        data = b"not allowed\n"
        member = tarfile.TarInfo("../dest-escape.txt")
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=payload.getvalue(), stderr=b""
        ),
    )
    dest = tmp_path / "dest"
    with pytest.raises(gitops.GitError, match="unsafe path"):
        gitops.archive_to(tmp_path, "HEAD", dest)
    assert not (tmp_path / "dest-escape.txt").exists()
