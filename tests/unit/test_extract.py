import subprocess
from pathlib import Path

import pytest

from docagent.config import ProjectConfig
from docagent.extraction.extract import FileChange, extract_file
from tests.fake_model import FakeModel

SV = """class apb_monitor extends uvm_monitor;
  bit enable;
  function new(string name);
  endfunction
endclass
"""


def git(repo: Path, *args: str):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "src"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.email", "t@t.t")
    git(repo, "config", "user.name", "t")
    (repo / "a.sv").write_text(SV)
    (repo / "bin.dat").write_bytes(b"\x00\x01\x02")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "init")
    return repo


def head(repo: Path) -> str:
    return (
        git(repo, "rev-parse", "HEAD")
        or subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True
        )
        .stdout.decode()
        .strip()
    )


def _head(repo: Path) -> str:
    return (
        subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True
        )
        .stdout.decode()
        .strip()
    )


def test_extract_happy_path(repo):
    cfg = ProjectConfig(branch="master")
    model = FakeModel()
    result = extract_file(
        repo, cfg, model, FileChange(status="A", path="a.sv"), _head(repo)
    )
    assert result.status == "ok"
    assert result.manifest is not None
    assert result.manifest.classes[0].name == "apb_monitor"
    assert result.manifest.classes[0].kind == "component"
    assert result.manifest.blob_sha


def test_validation_retry_then_partial(repo):
    cfg = ProjectConfig(branch="master", max_validation_retries=2)
    model = FakeModel()
    from docagent.extraction.prompts import ChunkExtraction

    original = model.handler

    def bad_handler(schema, system, user):
        if schema is ChunkExtraction:
            out = original(schema, system, user)
            for cls in out.classes:
                cls.fields = []
            return out
        return original(schema, system, user)

    model.handler = bad_handler
    result = extract_file(
        repo, cfg, model, FileChange(status="A", path="a.sv"), _head(repo)
    )
    assert result.status == "ok"


def test_partial_after_persistent_failure(repo):
    cfg = ProjectConfig(branch="master", max_validation_retries=2)
    model = FakeModel()
    from docagent.extraction.prompts import ChunkExtraction
    from docagent.schemas.evidence import Evidence

    original = model.handler

    def bad_handler(schema, system, user):
        if schema is ChunkExtraction:
            out = original(schema, system, user)
            for cls in out.classes:
                cls.declaration = Evidence(
                    file_path=cls.declaration.file_path,
                    start_line=cls.declaration.start_line,
                    end_line=cls.declaration.end_line,
                    quote="bogus quote not in source",
                )
            return out
        return original(schema, system, user)

    model.handler = bad_handler
    result = extract_file(
        repo, cfg, model, FileChange(status="A", path="a.sv"), _head(repo)
    )
    assert result.status == "partial"
    assert result.manifest is not None
    assert result.manifest.classes == []
    assert any("PARTIAL" in w for w in result.manifest.extraction_warnings)


def test_binary_skipped(repo):
    cfg = ProjectConfig(branch="master")
    result = extract_file(
        repo, cfg, FakeModel(), FileChange(status="A", path="bin.dat"), _head(repo)
    )
    assert result.status == "skipped"
    assert result.skipped_reason == "binary content"


def test_deleted_never_extracts(repo):
    cfg = ProjectConfig(branch="master")
    model = FakeModel()
    result = extract_file(
        repo, cfg, model, FileChange(status="D", path="a.sv"), _head(repo)
    )
    assert result.status == "deleted"
    assert model.stats.calls == 0


def test_redaction_applied(repo):
    (repo / "secret.sv").write_text(
        "class s extends uvm_object;\n"
        '  string token = "abc123";\n'
        "  // password=hunter2secret\n"
        "endclass\n"
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "add secret")
    cfg = ProjectConfig(branch="master")
    model = FakeModel()
    result = extract_file(
        repo, cfg, model, FileChange(status="A", path="secret.sv"), _head(repo)
    )
    assert any("redacted" in w for w in result.warnings)
    for _, _, user in model.calls:
        assert "hunter2secret" not in user
