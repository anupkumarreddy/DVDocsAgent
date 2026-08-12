from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import Evidence, StrictModel, SymbolRef


class HierarchyEdge(StrictModel):
    parent_symbol_id: str
    child_type: str
    instance_name: str
    evidence: list[Evidence]
    status: Literal["verified", "ambiguous"]


class Connection(StrictModel):
    owner_symbol_id: str
    source_expr: str
    target_expr: str
    kind: Literal["analysis", "seq_pull", "tlm", "config_db", "unknown"]
    evidence: list[Evidence]
    resolved_endpoints: list[SymbolRef] = Field(default_factory=list)
    status: Literal["verified", "ambiguous", "unresolved"]
    reason: str = ""


class ConnectivityGraph(StrictModel):
    hierarchy: list[HierarchyEdge] = Field(default_factory=list)
    connections: list[Connection] = Field(default_factory=list)
