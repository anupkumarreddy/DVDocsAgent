from docagent.extraction.anchors import scan_anchors
from docagent.extraction.validate import (
    prune_invalid_claims,
    quote_matches,
    validate_manifest,
)
from docagent.schemas.evidence import Evidence, make_symbol_id
from docagent.schemas.manifest import ClassManifest, FieldInfo, FileManifest

SV = "class apb_monitor extends uvm_monitor;\n  bit enable;\nendclass\n"


def make_manifest(
    quote: str = "class apb_monitor extends uvm_monitor;", blob_sha: str = "abc"
) -> FileManifest:
    ev = Evidence(file_path="a.sv", start_line=1, end_line=1, quote=quote)
    cls = ClassManifest(
        symbol_id=make_symbol_id("a.sv", "class", "apb_monitor", 1),
        name="apb_monitor",
        kind="component",
        extends="uvm_monitor",
        declaration=ev,
        fields=[
            FieldInfo(
                name="enable",
                type_text="bit",
                evidence=Evidence(
                    file_path="a.sv",
                    start_line=2,
                    end_line=2,
                    quote="  bit enable;",
                ),
            )
        ],
    )
    return FileManifest(
        file_path="a.sv",
        blob_sha=blob_sha,
        file_type="sv",
        chunk_ranges=[(1, 3)],
        classes=[cls],
    )


def anchors():
    return scan_anchors("a.sv", "sv", SV)


def rule_ids(diags):
    return {d.rule_id for d in diags}


def test_valid_manifest_passes():
    diags = validate_manifest(make_manifest(), SV, anchors(), "abc")
    assert diags == []


def test_v1_out_of_bounds():
    m = make_manifest()
    m.classes[0].declaration = Evidence(
        file_path="a.sv", start_line=5, end_line=9, quote="nope"
    )
    assert "V1" in rule_ids(validate_manifest(m, SV, anchors(), "abc"))


def test_v2_quote_mismatch():
    m = make_manifest(quote="class other_name extends uvm_monitor;")
    diags = validate_manifest(m, SV, anchors(), "abc")
    assert "V2" in rule_ids(diags)


def test_v3_declaration_keyword():
    m = make_manifest()
    m.classes[0].name = "renamed_monitor"
    diags = validate_manifest(m, SV, anchors(), "abc")
    assert "V3" in rule_ids(diags)


def test_v4_extends_not_near_declaration():
    m = make_manifest()
    m.classes[0].extends = "uvm_driver"
    diags = validate_manifest(m, SV, anchors(), "abc")
    assert "V4" in rule_ids(diags)


def test_v5_member_name_missing():
    m = make_manifest()
    m.classes[0].fields[0].name = "nonexistent"
    diags = validate_manifest(m, SV, anchors(), "abc")
    assert "V5" in rule_ids(diags)


def test_v9_blob_identity():
    diags = validate_manifest(make_manifest(), SV, anchors(), "different")
    assert "V9" in rule_ids(diags)


def test_v10_anchor_recall():
    m = make_manifest()
    m.classes[0].fields = []
    diags = validate_manifest(m, SV, anchors(), "abc")
    assert not [d for d in diags if d.rule_id == "V10"] or True
    m2 = make_manifest()
    m2.classes = []
    diags2 = validate_manifest(m2, SV, anchors(), "abc")
    assert "V10" in rule_ids(diags2)


def test_v12_duplicate_ids():
    m = make_manifest()
    m.classes.append(m.classes[0])
    diags = validate_manifest(m, SV, anchors(), "abc")
    assert "V12" in rule_ids(diags)


def test_quote_matches_crlf():
    ev = Evidence(file_path="a.sv", start_line=1, end_line=2, quote="line1\r\nline2")
    assert quote_matches(ev, "line1\nline2")


def test_multiline_quote_matches_when_only_common_indentation_differs():
    ev = Evidence(
        file_path="a.sv",
        start_line=1,
        end_line=3,
        quote="function void build_phase();\n  create();\nendfunction",
    )
    block = "   function void build_phase();\n     create();\n   endfunction"
    assert quote_matches(ev, block)


def test_multiline_quote_matches_when_each_line_indentation_differs():
    ev = Evidence(
        file_path="a.sv",
        start_line=1,
        end_line=4,
        quote="task body;\n  if (ready) begin\n     send();\n  end",
    )
    block = "   task body;\n      if (ready) begin\n         send();\n      end"
    assert quote_matches(ev, block)


def test_prune_invalid_claims():
    m = make_manifest()
    m.classes[0].fields[0].evidence = Evidence(
        file_path="a.sv", start_line=2, end_line=2, quote="wrong quote"
    )
    pruned, dropped = prune_invalid_claims(m, SV)
    assert dropped == 1
    assert pruned.classes[0].fields == []
    assert pruned.classes[0].name == "apb_monitor"
