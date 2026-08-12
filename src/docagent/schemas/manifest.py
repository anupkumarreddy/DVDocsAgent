from __future__ import annotations

from typing import Literal

from pydantic import Field

from .evidence import Evidence, StrictModel

ClassKind = Literal[
    "component",
    "object",
    "sequence",
    "sequence_item",
    "test",
    "config",
    "reg_block",
    "unknown",
]


class FieldInfo(StrictModel):
    name: str
    type_text: str
    is_rand: bool = False
    comment: str = ""
    evidence: Evidence


class MethodInfo(StrictModel):
    name: str
    kind: Literal["function", "task", "constraint", "covergroup"]
    signature: str = ""
    is_virtual: bool = False
    comment: str = ""
    evidence: Evidence


class ConfigDBAccess(StrictModel):
    operation: Literal["set", "get"]
    type_text: str = ""
    context_expr: str = ""
    instance_expr: str = ""
    key_expr: str
    key_literal: str | None = None
    value_expr: str = ""
    evidence: Evidence


class PortInfo(StrictModel):
    name: str
    type_text: str
    direction: Literal["port", "export", "imp", "fifo", "seq_pull", "unknown"]
    evidence: Evidence


class ConnectCall(StrictModel):
    source_expr: str
    target_expr: str
    evidence: Evidence


class OverrideInfo(StrictModel):
    kind: Literal["type", "instance"]
    original_expr: str
    replacement_expr: str
    instance_path_expr: str = ""
    evidence: Evidence


class SubcomponentInfo(StrictModel):
    instance_name: str
    type_name: str
    create_expr: str
    evidence: Evidence


class SequenceStart(StrictModel):
    sequence_type: str
    sequencer_expr: str = ""
    evidence: Evidence


class MacroUse(StrictModel):
    name: str
    args_text: str = ""
    evidence: Evidence


class PhaseImplementation(StrictModel):
    name: str
    evidence: Evidence


class ClassManifest(StrictModel):
    symbol_id: str
    name: str
    qualified_name: str = ""
    kind: ClassKind
    extends: str = ""
    declaration: Evidence
    macros: list[MacroUse] = Field(default_factory=list)
    fields: list[FieldInfo] = Field(default_factory=list)
    methods: list[MethodInfo] = Field(default_factory=list)
    config_db: list[ConfigDBAccess] = Field(default_factory=list)
    ports: list[PortInfo] = Field(default_factory=list)
    connect_calls: list[ConnectCall] = Field(default_factory=list)
    overrides: list[OverrideInfo] = Field(default_factory=list)
    phases: list[PhaseImplementation] = Field(default_factory=list)
    subcomponents: list[SubcomponentInfo] = Field(default_factory=list)
    sequences_started: list[SequenceStart] = Field(default_factory=list)


class DesignUnitInfo(StrictModel):
    symbol_id: str
    name: str
    kind: Literal["interface", "module", "package"]
    declaration: Evidence


class BuildFact(StrictModel):
    kind: Literal[
        "include",
        "import",
        "filelist_ref",
        "source_ref",
        "make_target",
        "plusarg",
        "environment_read",
        "command",
        "regression_test",
        "other",
    ]
    name: str
    value: str = ""
    evidence: Evidence


class DocHint(StrictModel):
    claim: str
    trust: Literal["untrusted_doc"] = "untrusted_doc"
    evidence: Evidence


class FileManifest(StrictModel):
    schema_version: Literal[1] = 1
    file_path: str
    blob_sha: str
    file_type: Literal[
        "sv",
        "svh",
        "filelist",
        "makefile",
        "script",
        "regress_config",
        "readme_hint",
        "other_text",
    ]
    package: str = ""
    chunk_ranges: list[tuple[int, int]] = Field(default_factory=list)
    classes: list[ClassManifest] = Field(default_factory=list)
    design_units: list[DesignUnitInfo] = Field(default_factory=list)
    build_facts: list[BuildFact] = Field(default_factory=list)
    doc_hints: list[DocHint] = Field(default_factory=list)
    extraction_warnings: list[str] = Field(default_factory=list)
