from docagent.planning.connectivity import build_connectivity
from docagent.schemas.evidence import Evidence, make_symbol_id
from docagent.schemas.manifest import (
    ClassManifest,
    ConnectCall,
    FieldInfo,
    FileManifest,
    PortInfo,
    SubcomponentInfo,
)


def _ev(path: str = "e.sv"):
    return Evidence(file_path=path, start_line=1, end_line=1, quote="q")


def _cls(path, name, kind="component", **kw) -> ClassManifest:
    return ClassManifest(
        symbol_id=make_symbol_id(path, "class", name, 1),
        name=name,
        kind=kind,
        declaration=_ev(path),
        **kw,
    )


def test_endpoint_existence_is_not_a_connection():
    monitor = _cls(
        "mon.sv",
        "mon",
        ports=[
            PortInfo(
                name="ap",
                type_text="uvm_analysis_port",
                direction="port",
                evidence=_ev("mon.sv"),
            )
        ],
    )
    sb = _cls("sb.sv", "sb", ports=[])
    env = _cls(
        "env.sv",
        "env",
        fields=[
            FieldInfo(name="m", type_text="mon", evidence=_ev()),
            FieldInfo(name="s", type_text="sb", evidence=_ev()),
        ],
    )
    manifests = {
        p: FileManifest(file_path=p, blob_sha="b", file_type="sv", classes=[c])
        for p, c in (("mon.sv", monitor), ("sb.sv", sb), ("env.sv", env))
    }
    graph = build_connectivity(manifests)
    assert graph.connections == []


def test_literal_connect_verified():
    monitor = _cls(
        "mon.sv",
        "mon",
        ports=[
            PortInfo(
                name="ap",
                type_text="uvm_analysis_port",
                direction="port",
                evidence=_ev("mon.sv"),
            )
        ],
    )
    env = _cls(
        "env.sv",
        "env",
        fields=[
            FieldInfo(name="m", type_text="mon", evidence=_ev()),
            FieldInfo(name="s", type_text="sb", evidence=_ev()),
        ],
        subcomponents=[
            SubcomponentInfo(
                instance_name="m",
                type_name="mon",
                create_expr="m = mon::create",
                evidence=_ev(),
            ),
        ],
        connect_calls=[
            ConnectCall(
                source_expr="m.ap", target_expr="s.analysis_export", evidence=_ev()
            )
        ],
    )
    sb = _cls(
        "sb.sv",
        "sb",
        ports=[
            PortInfo(
                name="analysis_export",
                type_text="uvm_analysis_imp",
                direction="imp",
                evidence=_ev("sb.sv"),
            )
        ],
    )
    manifests = {
        p: FileManifest(file_path=p, blob_sha="b", file_type="sv", classes=[c])
        for p, c in (("mon.sv", monitor), ("env.sv", env), ("sb.sv", sb))
    }
    graph = build_connectivity(manifests)
    verified = [c for c in graph.connections if c.status == "verified"]
    assert len(verified) == 1
    assert verified[0].kind == "analysis"
    assert any(
        e.status == "verified" and e.instance_name == "m" for e in graph.hierarchy
    )


def test_unresolved_connect_reported():
    env = _cls(
        "env.sv",
        "env",
        connect_calls=[
            ConnectCall(
                source_expr="ghost.ap", target_expr="nowhere.in", evidence=_ev()
            )
        ],
    )
    manifests = {
        "env.sv": FileManifest(
            file_path="env.sv", blob_sha="b", file_type="sv", classes=[env]
        )
    }
    graph = build_connectivity(manifests)
    assert graph.connections[0].status == "unresolved"
