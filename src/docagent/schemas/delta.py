from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import StrictModel

DeltaKind = Literal[
    "file_added",
    "file_modified",
    "file_deleted",
    "file_renamed",
    "file_copied",
    "extraction_status_changed",
    "symbol_added",
    "symbol_removed",
    "symbol_moved",
    "symbol_kind_changed",
    "symbol_base_changed",
    "member_change",
    "config_change",
    "connectivity_change",
    "build_change",
    "model_nondeterminism",
]


class Delta(StrictModel):
    kind: DeltaKind
    file_path: str = ""
    symbol_id: str = ""
    summary: str = ""
    details: dict[str, str] = Field(default_factory=dict)
    requires_review: bool = False


class DeltaSet(StrictModel):
    deltas: list[Delta] = Field(default_factory=list)

    def of_kind(self, *kinds: str) -> list[Delta]:
        return [d for d in self.deltas if d.kind in kinds]
