from docagent.extraction.extract import FileResult
from docagent.planning.reconcile import reconcile
from docagent.schemas.evidence import Evidence, make_symbol_id
from docagent.schemas.manifest import ClassManifest, FileManifest
from docagent.state import StateModel


def _manifest(path: str, name: str = "foo", line: int = 1) -> FileManifest:
    ev = Evidence(
        file_path=path,
        start_line=line,
        end_line=line,
        quote=f"class {name} extends uvm_component;",
    )
    cls = ClassManifest(
        symbol_id=make_symbol_id(path, "class", name, line),
        name=name,
        kind="component",
        extends="uvm_component",
        declaration=ev,
    )
    return FileManifest(file_path=path, blob_sha="b", file_type="sv", classes=[cls])


def test_failed_file_kept_stale_and_pending():
    prev = {"a.sv": _manifest("a.sv")}
    results = [FileResult(path="a.sv", status="error", warnings=["boom"])]
    state = StateModel()
    rec = reconcile(prev, results, state, "run1", "sha1")
    assert "a.sv" in rec.manifests
    assert "a.sv" in rec.stale_files
    assert "a.sv" in rec.pending_files


def test_first_sync_error_is_pending_for_retry():
    results = [FileResult(path="new.sv", status="error", warnings=["boom"])]
    rec = reconcile({}, results, StateModel(), "run1", "sha1")
    assert rec.failed_files == ["new.sv"]
    assert rec.pending_files == ["new.sv"]


def test_skipped_file_is_reported_separately_not_failed_or_pending():
    results = [
        FileResult(path="large.sv", status="skipped", skipped_reason="oversized")
    ]
    rec = reconcile({}, results, StateModel(), "run1", "sha1")
    assert rec.failed_files == []
    assert rec.pending_files == []


def test_deleted_file_tombstone():
    prev = {"a.sv": _manifest("a.sv")}
    results = [FileResult(path="a.sv", status="deleted")]
    rec = reconcile(prev, results, StateModel(), "run1", "sha1")
    assert "a.sv" not in rec.manifests
    assert "a.sv" in rec.deleted_files
    assert any(e.symbol_id.startswith("a.sv::") for e in rec.newly_deprecated)


def test_rename_carries_identity():
    prev = {"old.sv": _manifest("old.sv", name="widget")}
    new_manifest = _manifest("new.sv", name="widget")
    results = [
        FileResult(path="new.sv", status="ok", old_path="old.sv", manifest=new_manifest)
    ]
    rec = reconcile(prev, results, StateModel(), "run1", "sha1")
    assert len(rec.rename_matches) == 1
    m = rec.rename_matches[0]
    assert m.old_symbol_id.startswith("old.sv::")
    assert m.new_symbol_id.startswith("new.sv::")


def test_failed_extraction_is_not_confirmed_removal():
    prev = {"a.sv": _manifest("a.sv")}
    results = [FileResult(path="a.sv", status="error")]
    rec = reconcile(prev, results, StateModel(), "run1", "sha1")
    assert rec.newly_deprecated == []


def test_second_absence_archives():
    prev = {"a.sv": _manifest("a.sv")}
    state = StateModel()
    rec1 = reconcile(
        prev, [FileResult(path="a.sv", status="deleted")], state, "run1", "sha1"
    )
    for e in rec1.newly_deprecated:
        state.deprecation_pending[e.symbol_id] = e
    rec2 = reconcile(
        {}, [FileResult(path="a.sv", status="deleted")], state, "run2", "sha2"
    )
    assert rec2.archive_ready
