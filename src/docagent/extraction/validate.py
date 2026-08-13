from __future__ import annotations

import textwrap

from ..paths import PathSafetyError, normalize_repo_path
from ..schemas.evidence import Evidence, StrictModel
from ..schemas.manifest import ClassManifest, FileManifest
from .anchors import Anchor, AnchorSet


class Diagnostic(StrictModel):
    rule_id: str
    severity: str = "error"
    message: str
    symbol_id: str = ""
    evidence: Evidence | None = None


def normalize_eols(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def evidence_block(lines: list[str], ev: Evidence) -> str | None:
    if ev.start_line < 1 or ev.end_line < ev.start_line or ev.end_line > len(lines):
        return None
    return "\n".join(lines[ev.start_line - 1 : ev.end_line])


def quote_matches(ev: Evidence, block: str) -> bool:
    quote = normalize_eols(ev.quote).strip("\n")
    if quote and quote in block:
        return True
    stripped_lines = "\n".join(line.rstrip() for line in block.split("\n"))
    stripped_quote = "\n".join(line.rstrip() for line in quote.split("\n"))
    if stripped_quote and stripped_quote in stripped_lines:
        return True
    dedented_block = textwrap.dedent(stripped_lines)
    dedented_quote = textwrap.dedent(stripped_quote)
    if dedented_quote and dedented_quote in dedented_block:
        return True
    indentation_normalized_block = "\n".join(
        line.lstrip() for line in stripped_lines.split("\n")
    )
    indentation_normalized_quote = "\n".join(
        line.lstrip() for line in stripped_quote.split("\n")
    )
    return (
        bool(indentation_normalized_quote)
        and indentation_normalized_quote in indentation_normalized_block
    )


def _iter_claims(manifest: FileManifest):
    for cls in manifest.classes:
        yield cls.symbol_id, "declaration", cls.declaration
        for item in cls.macros:
            yield cls.symbol_id, "macro", item.evidence
        for item in cls.fields:
            yield cls.symbol_id, "field", item.evidence
        for item in cls.methods:
            yield cls.symbol_id, "method", item.evidence
        for item in cls.config_db:
            yield cls.symbol_id, "config_db", item.evidence
        for item in cls.ports:
            yield cls.symbol_id, "port", item.evidence
        for item in cls.connect_calls:
            yield cls.symbol_id, "connect", item.evidence
        for item in cls.overrides:
            yield cls.symbol_id, "override", item.evidence
        for item in cls.phases:
            yield cls.symbol_id, "phase", item.evidence
        for item in cls.subcomponents:
            yield cls.symbol_id, "subcomponent", item.evidence
        for item in cls.sequences_started:
            yield cls.symbol_id, "sequence_start", item.evidence
    for unit in manifest.design_units:
        yield unit.symbol_id, "design_unit", unit.declaration
    for fact in manifest.build_facts:
        yield "", f"build_fact:{fact.kind}", fact.evidence
    for hint in manifest.doc_hints:
        yield "", "doc_hint", hint.evidence


def _check_evidence(
    ev: Evidence, lines: list[str], symbol_id: str, ctx: str
) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    if ev.start_line < 1 or ev.end_line < ev.start_line or ev.end_line > len(lines):
        diags.append(
            Diagnostic(
                rule_id="V1",
                message=(
                    f"{ctx}: evidence lines {ev.start_line}-{ev.end_line} out of "
                    f"bounds (file has {len(lines)} lines)"
                ),
                symbol_id=symbol_id,
                evidence=ev,
            )
        )
        return diags
    block = evidence_block(lines, ev)
    assert block is not None
    if not quote_matches(ev, block):
        diags.append(
            Diagnostic(
                rule_id="V2",
                message=f"{ctx}: quote does not match cited lines "
                f"{ev.start_line}-{ev.end_line}",
                symbol_id=symbol_id,
                evidence=ev,
            )
        )
    try:
        if normalize_repo_path(ev.file_path) != ev.file_path:
            diags.append(
                Diagnostic(
                    rule_id="V12",
                    message=f"{ctx}: evidence path not normalized: {ev.file_path!r}",
                    symbol_id=symbol_id,
                    evidence=ev,
                )
            )
    except PathSafetyError:
        diags.append(
            Diagnostic(
                rule_id="V12",
                message=f"{ctx}: unsafe evidence path: {ev.file_path!r}",
                symbol_id=symbol_id,
                evidence=ev,
            )
        )
    return diags


_DECL_KEYWORDS = {
    "class": "class",
    "interface": "interface",
    "module": "module",
    "package": "package",
}
_METHOD_KEYWORDS = {
    "function": "function",
    "task": "task",
    "constraint": "constraint",
    "covergroup": "covergroup",
}


def _check_class(cls: ClassManifest, lines: list[str]) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    block = evidence_block(lines, cls.declaration) or ""
    if cls.name not in block or "class" not in block:
        diags.append(
            Diagnostic(
                rule_id="V3",
                message=f"class {cls.name}: declaration evidence lacks 'class' "
                f"keyword or name",
                symbol_id=cls.symbol_id,
                evidence=cls.declaration,
            )
        )
    if cls.extends:
        near = "\n".join(
            lines[
                cls.declaration.start_line - 1 : min(
                    cls.declaration.end_line + 2, len(lines)
                )
            ]
        )
        if cls.extends not in block and cls.extends not in near:
            diags.append(
                Diagnostic(
                    rule_id="V4",
                    message=f"class {cls.name}: extends text {cls.extends!r} not "
                    f"found in/near declaration evidence",
                    symbol_id=cls.symbol_id,
                    evidence=cls.declaration,
                )
            )
    for field in cls.fields:
        fblock = evidence_block(lines, field.evidence) or ""
        if field.name not in fblock:
            diags.append(
                Diagnostic(
                    rule_id="V5",
                    message=f"field {field.name}: name not in cited evidence",
                    symbol_id=cls.symbol_id,
                    evidence=field.evidence,
                )
            )
    for method in cls.methods:
        mblock = evidence_block(lines, method.evidence) or ""
        keyword = _METHOD_KEYWORDS[method.kind]
        if method.name not in mblock or keyword not in mblock:
            diags.append(
                Diagnostic(
                    rule_id="V5",
                    message=f"{method.kind} {method.name}: name or keyword not in "
                    f"cited evidence",
                    symbol_id=cls.symbol_id,
                    evidence=method.evidence,
                )
            )
    for access in cls.config_db:
        cblock = evidence_block(lines, access.evidence) or ""
        needle = access.key_literal or access.key_expr
        if needle not in cblock:
            diags.append(
                Diagnostic(
                    rule_id="V6",
                    message=f"config_db {access.operation}: key {needle!r} not in "
                    f"cited evidence",
                    symbol_id=cls.symbol_id,
                    evidence=access.evidence,
                )
            )
    for port in cls.ports:
        pblock = evidence_block(lines, port.evidence) or ""
        if port.name not in pblock:
            diags.append(
                Diagnostic(
                    rule_id="V7",
                    message=f"port {port.name}: name not in cited evidence",
                    symbol_id=cls.symbol_id,
                    evidence=port.evidence,
                )
            )
    for call in cls.connect_calls:
        cblock = evidence_block(lines, call.evidence) or ""
        if call.source_expr not in cblock or call.target_expr not in cblock:
            diags.append(
                Diagnostic(
                    rule_id="V7",
                    message=f"connect: {call.source_expr!r} or {call.target_expr!r} "
                    f"not in cited evidence",
                    symbol_id=cls.symbol_id,
                    evidence=call.evidence,
                )
            )
    for sub in cls.subcomponents:
        sblock = evidence_block(lines, sub.evidence) or ""
        if sub.create_expr not in sblock and (
            sub.instance_name not in sblock or "create" not in sblock
        ):
            diags.append(
                Diagnostic(
                    rule_id="V8",
                    message=f"create: {sub.create_expr!r} not in cited evidence",
                    symbol_id=cls.symbol_id,
                    evidence=sub.evidence,
                )
            )
    for ovr in cls.overrides:
        oblock = evidence_block(lines, ovr.evidence) or ""
        if ovr.original_expr not in oblock or ovr.replacement_expr not in oblock:
            diags.append(
                Diagnostic(
                    rule_id="V8",
                    message=f"override: {ovr.original_expr!r}/{ovr.replacement_expr!r}"
                    f" not in cited evidence",
                    symbol_id=cls.symbol_id,
                    evidence=ovr.evidence,
                )
            )
    return diags


def _anchor_covered(anchor: Anchor, spans: list[tuple[int, int]]) -> bool:
    return any(start <= anchor.line <= end for start, end in spans)


def _anchor_coverage(manifest: FileManifest, anchors: AnchorSet) -> list[Diagnostic]:
    diags: list[Diagnostic] = []
    if manifest.file_type == "readme_hint":
        return diags

    def spans_of(evidences) -> list[tuple[int, int]]:
        return [(e.start_line, e.end_line) for e in evidences]

    class_spans = spans_of([c.declaration for c in manifest.classes])
    method_spans = spans_of([m.evidence for c in manifest.classes for m in c.methods])
    configdb_spans = spans_of(
        [a.evidence for c in manifest.classes for a in c.config_db]
    )
    connect_spans = spans_of(
        [c.evidence for c in manifest.classes for c in c.connect_calls]
    )
    create_spans = spans_of(
        [s.evidence for c in manifest.classes for s in c.subcomponents]
    )
    override_spans = spans_of(
        [o.evidence for c in manifest.classes for o in c.overrides]
    )
    unit_spans = spans_of([u.declaration for u in manifest.design_units])
    fact_spans = spans_of([f.evidence for f in manifest.build_facts])

    mapping = {
        "class_decl": (class_spans, "class declaration"),
        "interface_decl": (unit_spans, "interface declaration"),
        "module_decl": (unit_spans, "module declaration"),
        "package_decl": (unit_spans, "package declaration"),
        "function_decl": (method_spans, "function declaration"),
        "task_decl": (method_spans, "task declaration"),
        "config_db": (configdb_spans + fact_spans, "uvm_config_db call"),
        "connect": (connect_spans, ".connect() call"),
        "create": (create_spans, "create() call"),
        "override": (override_spans, "factory override"),
        "plusarg": (fact_spans, "plusarg access"),
        "include": (fact_spans, "`include"),
        "import": (fact_spans, "import"),
        "make_target": (fact_spans, "make target"),
        "filelist_ref": (fact_spans, "filelist reference"),
        "regression_test": (fact_spans, "regression entry"),
        "environment_read": (fact_spans, "environment read"),
    }
    for anchor in anchors.anchors:
        entry = mapping.get(anchor.kind)
        if entry is None:
            continue
        spans, label = entry
        if not _anchor_covered(anchor, spans):
            diags.append(
                Diagnostic(
                    rule_id="V10",
                    message=f"unrepresented {label} anchor at line {anchor.line}: "
                    f"{anchor.text[:120]!r}",
                )
            )
    return diags


def validate_manifest(
    manifest: FileManifest,
    blob_text: str,
    anchors: AnchorSet,
    expected_blob_sha: str,
) -> list[Diagnostic]:
    lines = normalize_eols(blob_text).split("\n")
    diags: list[Diagnostic] = []

    if manifest.blob_sha != expected_blob_sha:
        diags.append(
            Diagnostic(
                rule_id="V9",
                message=f"manifest blob_sha {manifest.blob_sha} != actual "
                f"{expected_blob_sha}",
            )
        )
    try:
        if normalize_repo_path(manifest.file_path) != manifest.file_path:
            diags.append(
                Diagnostic(
                    rule_id="V12",
                    message=f"manifest path not normalized: {manifest.file_path!r}",
                )
            )
    except PathSafetyError:
        diags.append(
            Diagnostic(
                rule_id="V12",
                message=f"unsafe manifest path: {manifest.file_path!r}",
            )
        )

    for symbol_id, ctx, ev in _iter_claims(manifest):
        diags.extend(_check_evidence(ev, lines, symbol_id, ctx))

    seen_ids: set[str] = set()
    for cls in manifest.classes:
        if cls.symbol_id in seen_ids:
            diags.append(
                Diagnostic(
                    rule_id="V12",
                    message=f"duplicate symbol id {cls.symbol_id}",
                    symbol_id=cls.symbol_id,
                )
            )
        seen_ids.add(cls.symbol_id)
        diags.extend(_check_class(cls, lines))
    for unit in manifest.design_units:
        if unit.symbol_id in seen_ids:
            diags.append(
                Diagnostic(
                    rule_id="V12",
                    message=f"duplicate symbol id {unit.symbol_id}",
                    symbol_id=unit.symbol_id,
                )
            )
        seen_ids.add(unit.symbol_id)
        block = evidence_block(lines, unit.declaration) or ""
        if unit.name not in block or unit.kind not in block:
            diags.append(
                Diagnostic(
                    rule_id="V3",
                    message=f"{unit.kind} {unit.name}: declaration evidence lacks "
                    f"keyword or name",
                    symbol_id=unit.symbol_id,
                    evidence=unit.declaration,
                )
            )

    for fact in manifest.build_facts:
        block = evidence_block(lines, fact.evidence) or ""
        if (
            fact.kind in ("plusarg", "make_target", "filelist_ref", "include", "import")
            and fact.name
            and fact.name not in block
        ):
            diags.append(
                Diagnostic(
                    rule_id="V6",
                    message=f"{fact.kind} {fact.name!r}: name not in cited evidence",
                    evidence=fact.evidence,
                )
            )

    diags.extend(_anchor_coverage(manifest, anchors))
    return diags


def prune_invalid_claims(
    manifest: FileManifest, blob_text: str
) -> tuple[FileManifest, int]:
    lines = normalize_eols(blob_text).split("\n")
    dropped = 0

    def keep(symbol_id: str, ctx: str, ev: Evidence) -> bool:
        nonlocal dropped
        ok = not _check_evidence(ev, lines, symbol_id, ctx)
        if not ok:
            dropped += 1
        return ok

    data = manifest.model_dump()
    for ci, cls in enumerate(manifest.classes):
        cdata = data["classes"][ci]
        if _check_evidence(cls.declaration, lines, cls.symbol_id, "declaration"):
            dropped += 1
            cdata["__drop__"] = True
            continue
        for coll in (
            "macros",
            "fields",
            "methods",
            "config_db",
            "ports",
            "connect_calls",
            "overrides",
            "phases",
            "subcomponents",
            "sequences_started",
        ):
            items = getattr(cls, coll)
            kept = [item for item in items if keep(cls.symbol_id, coll, item.evidence)]
            cdata[coll] = [i.model_dump(mode="json") for i in kept]
    data["classes"] = [c for c in data["classes"] if not c.pop("__drop__", False)]
    for coll in ("design_units", "build_facts", "doc_hints"):
        items = getattr(manifest, coll)
        kept = []
        for item in items:
            ev = item.declaration if coll == "design_units" else item.evidence
            if keep("", coll, ev):
                kept.append(item.model_dump(mode="json"))
        data[coll] = kept
    pruned = FileManifest.model_validate(data)
    return pruned, dropped


def uncovered_anchor_warnings(manifest: FileManifest, anchors: AnchorSet) -> list[str]:
    return [d.message for d in _anchor_coverage(manifest, anchors)]
