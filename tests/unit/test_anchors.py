from docagent.extraction.anchors import scan_anchors

SV = """package apb_pkg;
class apb_monitor extends uvm_monitor;
  uvm_analysis_port #(apb_txn) ap;
  function new(string name);
  endfunction
  task run_phase(uvm_phase phase);
    if ($test$plusargs("DEBUG")) begin end
  endtask
endclass
endpackage
"""

MAKE = """SIM ?= vcs
compile:
\tvcs -f filelists/apb.f
regress: compile
\tpython3 scripts/run.py
"""


def test_sv_anchors():
    anchors = scan_anchors("uvc/apb/apb_monitor.sv", "sv", SV)
    kinds = [a.kind for a in anchors.anchors]
    assert "class_decl" in kinds
    assert "package_decl" in kinds
    assert "function_decl" in kinds
    assert "task_decl" in kinds
    assert "plusarg" in kinds
    cls = next(a for a in anchors.anchors if a.kind == "class_decl")
    assert cls.name == "apb_monitor"
    assert cls.line == 2


def test_make_anchors():
    anchors = scan_anchors("Makefile", "makefile", MAKE)
    kinds = [a.kind for a in anchors.anchors]
    assert kinds.count("make_target") == 2
    assert "filelist_ref" in kinds


def test_readme_no_anchors():
    anchors = scan_anchors("README.md", "readme_hint", "class fake extends nothing;")
    assert anchors.anchors == []
