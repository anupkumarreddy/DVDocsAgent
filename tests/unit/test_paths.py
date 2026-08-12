import pytest

from docagent.paths import (
    PathSafetyError,
    allocate_note_path,
    match_any,
    normalize_repo_path,
    sanitize_component,
)


def test_normalize_ok():
    assert normalize_repo_path("a/b/c.sv") == "a/b/c.sv"
    assert normalize_repo_path("./a//b.sv") == "a/b.sv"


def test_normalize_rejects_escape():
    with pytest.raises(PathSafetyError):
        normalize_repo_path("../evil.sv")
    with pytest.raises(PathSafetyError):
        normalize_repo_path("/abs/path.sv")
    with pytest.raises(PathSafetyError):
        normalize_repo_path("a/../../evil.sv")
    with pytest.raises(PathSafetyError):
        normalize_repo_path("a\0b.sv")
    with pytest.raises(PathSafetyError):
        normalize_repo_path("")


def test_sanitize_component():
    assert sanitize_component("my class.sv") == "my_class.sv"
    assert sanitize_component("a::b") == "a_b"
    assert sanitize_component("...") == "unnamed"


def test_allocate_note_path_collision():
    index = {"id1": "Reference Manual/apb/foo.md"}
    out = allocate_note_path(index, "Reference Manual/apb/foo.md", "id2")
    assert out != "Reference Manual/apb/foo.md"
    assert out.startswith("Reference Manual/apb/foo-")
    same = allocate_note_path(index, "Reference Manual/apb/foo.md", "id1")
    assert same == "Reference Manual/apb/foo.md"


def test_glob_matching():
    assert match_any("a/b/c.sv", ["**/*.sv"])
    assert match_any("c.sv", ["**/*.sv"])
    assert match_any("Makefile", ["Makefile"])
    assert not match_any("sub/Makefile", ["Makefile"])
    assert match_any("sub/Makefile", ["**/Makefile"])
    assert match_any("a/b/run_tests.py", ["**/*run*.py"])
    assert match_any("docs/a/b.md", ["docs/**/*.md"])
    assert not match_any("docs/a/b.md", ["src/**/*.md"])
    assert match_any(".git/x", [".git/**"])
    assert match_any("simv1/out.log", ["simv*/**"])
