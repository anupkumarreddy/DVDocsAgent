from __future__ import annotations

from ..schemas.connectivity import Connection, ConnectivityGraph, HierarchyEdge
from ..schemas.evidence import SymbolRef
from ..schemas.manifest import ClassManifest, FileManifest


class SymbolTable:
    def __init__(self, manifests: dict[str, FileManifest]):
        self.by_id: dict[str, ClassManifest] = {}
        self.by_name: dict[str, list[ClassManifest]] = {}
        for manifest in manifests.values():
            for cls in manifest.classes:
                self.by_id[cls.symbol_id] = cls
                self.by_name.setdefault(cls.name, []).append(cls)

    def resolve_type(self, type_name: str) -> ClassManifest | None:
        short = type_name.split("::")[-1]
        candidates = self.by_name.get(short, [])
        if len(candidates) == 1:
            return candidates[0]
        for c in candidates:
            if c.qualified_name == type_name:
                return c
        return None


def build_connectivity(manifests: dict[str, FileManifest]) -> ConnectivityGraph:
    table = SymbolTable(manifests)
    graph = ConnectivityGraph()

    for manifest in manifests.values():
        for cls in manifest.classes:
            field_types = {f.name: f.type_text for f in cls.fields}
            for sub in cls.subcomponents:
                declared = field_types.get(sub.instance_name)
                status = (
                    "verified"
                    if declared is not None
                    and declared.split("#")[0].strip() == sub.type_name
                    else "ambiguous"
                )
                graph.hierarchy.append(
                    HierarchyEdge(
                        parent_symbol_id=cls.symbol_id,
                        child_type=sub.type_name,
                        instance_name=sub.instance_name,
                        evidence=[sub.evidence],
                        status=status,  # type: ignore[arg-type]
                    )
                )
            for call in cls.connect_calls:
                graph.connections.append(
                    _resolve_connect(table, cls, field_types, call)
                )

    graph.connections.extend(_pair_config_db(manifests))
    return graph


def _resolve_connect(
    table: SymbolTable,
    owner: ClassManifest,
    field_types: dict[str, str],
    call,
) -> Connection:
    def split_endpoint(expr: str) -> tuple[str, str]:
        parts = expr.strip().split(".")
        if len(parts) >= 2:
            return parts[0], ".".join(parts[1:])
        return "", parts[0]

    src_inst, src_member = split_endpoint(call.source_expr)
    tgt_inst, tgt_member = split_endpoint(call.target_expr)

    resolved: list[SymbolRef] = []
    reasons: list[str] = []
    kind = "unknown"
    for inst, member, role in (
        (src_inst, src_member, "source"),
        (tgt_inst, tgt_member, "target"),
    ):
        if not inst:
            reasons.append(f"{role} endpoint {member!r} has no instance qualifier")
            continue
        type_name = field_types.get(inst)
        if type_name is None:
            sub = next(
                (s for s in owner.subcomponents if s.instance_name == inst), None
            )
            type_name = sub.type_name if sub else ""
        if not type_name:
            reasons.append(f"{role} instance {inst!r} not declared in owner")
            continue
        target_cls = table.resolve_type(type_name)
        if target_cls is None:
            reasons.append(
                f"{role} type {type_name!r} not found or ambiguous in symbol table"
            )
            continue
        port = next((p for p in target_cls.ports if p.name == member), None)
        if port is None:
            reasons.append(
                f"{role} member {member!r} not a known port of {target_cls.name}"
            )
            resolved.append(
                SymbolRef(symbol_id=target_cls.symbol_id, display_name=target_cls.name)
            )
            continue
        resolved.append(
            SymbolRef(symbol_id=target_cls.symbol_id, display_name=target_cls.name)
        )
        text = (port.type_text + " " + port.direction).lower()
        if "analysis" in text:
            kind = "analysis"
        elif "seq_pull" in text or "seq_item" in text:
            kind = "seq_pull"
        elif kind == "unknown":
            kind = "tlm"

    if len(resolved) == 2 and not reasons:
        status = "verified"
    elif resolved:
        status = "ambiguous"
    else:
        status = "unresolved"
    return Connection(
        owner_symbol_id=owner.symbol_id,
        source_expr=call.source_expr,
        target_expr=call.target_expr,
        kind=kind,  # type: ignore[arg-type]
        evidence=[call.evidence],
        resolved_endpoints=resolved,
        status=status,  # type: ignore[arg-type]
        reason="; ".join(reasons),
    )


def _pair_config_db(manifests: dict[str, FileManifest]) -> list[Connection]:
    from ..schemas.manifest import ConfigDBAccess

    sets: dict[str, list[tuple[ClassManifest, ConfigDBAccess]]] = {}
    gets: dict[str, list[tuple[ClassManifest, ConfigDBAccess]]] = {}
    for manifest in manifests.values():
        for cls in manifest.classes:
            for access in cls.config_db:
                if access.key_literal is None:
                    continue
                bucket = sets if access.operation == "set" else gets
                bucket.setdefault(access.key_literal, []).append((cls, access))
    out: list[Connection] = []
    for key in sorted(set(sets) | set(gets)):
        key_sets = sets.get(key, [])
        key_gets = gets.get(key, [])
        if key_sets and key_gets:
            for scls, saccess in key_sets:
                for gcls, gaccess in key_gets:
                    out.append(
                        Connection(
                            owner_symbol_id=scls.symbol_id,
                            source_expr=f"config_db.set:{key}",
                            target_expr=f"config_db.get:{key}",
                            kind="config_db",
                            evidence=[saccess.evidence, gaccess.evidence],
                            resolved_endpoints=[
                                SymbolRef(
                                    symbol_id=scls.symbol_id, display_name=scls.name
                                ),
                                SymbolRef(
                                    symbol_id=gcls.symbol_id, display_name=gcls.name
                                ),
                            ],
                            status="verified",
                        )
                    )
        else:
            side = key_sets or key_gets
            for cls, access in side:
                out.append(
                    Connection(
                        owner_symbol_id=cls.symbol_id,
                        source_expr=f"config_db.{access.operation}:{key}",
                        target_expr="",
                        kind="config_db",
                        evidence=[access.evidence],
                        status="ambiguous",
                        reason="single-sided config_db access; no matching "
                        f"{'get' if access.operation == 'set' else 'set'} found",
                    )
                )
    return out


def connectivity_changed(prev: ConnectivityGraph, cur: ConnectivityGraph) -> bool:
    import json

    def key(g: ConnectivityGraph) -> str:
        return json.dumps(g.model_dump(mode="json"), sort_keys=True)

    return key(prev) != key(cur)
