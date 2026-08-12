from __future__ import annotations

from pydantic import Field

from .evidence import Evidence, StrictModel


class RMNarration(StrictModel):
    overview: str
    members: str
    methods: str
    configuration: str
    overrides: str
    connectivity: str
    usage_notes: str
    citations: list[Evidence] = Field(default_factory=list)
    symbol_refs: list[str] = Field(default_factory=list)


class UMSectionNarration(StrictModel):
    body: str
    citations: list[Evidence] = Field(default_factory=list)
    symbol_refs: list[str] = Field(default_factory=list)
