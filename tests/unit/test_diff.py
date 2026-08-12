from docagent.extraction.extract import FileChange
from docagent.planning.diff import compute_deltas
from docagent.schemas.evidence import Evidence, make_symbol_id
from docagent.schemas.manifest import ClassManifest, FieldInfo, FileManifest


def _manifest(
    path: str, name: str, fields: list[str], blob: str = "b1"
) -> FileManifest:
    ev = Evidence(file_path=path, start_line=1, end_line=1, quote="q")
    cls = ClassManifest(
        symbol_id=make_symbol_id(path, "class", name, 1),
        name=name,
        kind="component",
        declaration=ev,
        fields=[
            FieldInfo(
                name=f,
                type_text="bit",
                evidence=Evidence(file_path=path, start_line=2, end_line=2, quote=f),
            )
            for f in fields
        ],
    )
    return FileManifest(file_path=path, blob_sha=blob, file_type="sv", classes=[cls])


def test_symbol_added_removed():
    prev = {"a.sv": _manifest("a.sv", "foo", ["x"])}
    cur = {"a.sv": _manifest("a.sv", "bar", ["x"], blob="b2")}
    deltas = compute_deltas(prev, cur, [FileChange(status="M", path="a.sv")])
    kinds = {d.kind for d in deltas}
    assert "symbol_removed" in kinds
    assert "symbol_added" in kinds


def test_member_change_detected():
    prev = {"a.sv": _manifest("a.sv", "foo", ["x"])}
    cur = {"a.sv": _manifest("a.sv", "foo", ["x", "y"], blob="b2")}
    deltas = compute_deltas(prev, cur, [FileChange(status="M", path="a.sv")])
    member = [d for d in deltas if d.kind == "member_change"]
    assert member and "fields" in member[0].details["collections"]


def test_ordering_churn_ignored():
    m1 = _manifest("a.sv", "foo", ["x", "y"])
    m2 = _manifest("a.sv", "foo", ["y", "x"])
    deltas = compute_deltas({"a.sv": m1}, {"a.sv": m2}, [])
    assert deltas == []


def test_same_blob_different_manifest_flags_nondeterminism():
    m1 = _manifest("a.sv", "foo", ["x"])
    m2 = _manifest("a.sv", "foo", ["x", "y"])
    deltas = compute_deltas({"a.sv": m1}, {"a.sv": m2}, [])
    assert any(d.kind == "model_nondeterminism" and d.requires_review for d in deltas)


def test_same_content_no_deltas():
    m1 = _manifest("a.sv", "foo", ["x"])
    deltas = compute_deltas({"a.sv": m1}, {"a.sv": m1}, [])
    assert deltas == []
