from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field

from .. import gitops
from ..config import ProjectConfig
from ..models import (
    PermanentModelError,
    StructuredModel,
    TransientModelError,
    with_transient_retry,
)
from ..schemas.evidence import StrictModel, make_symbol_id
from ..schemas.manifest import (
    BuildFact,
    ClassManifest,
    DesignUnitInfo,
    DocHint,
    FileManifest,
)
from .anchors import scan_anchors
from .chunking import chunk_lines
from .classify import classify_path
from .prompts import (
    EXTRACTION_SYSTEM_PROMPT,
    ChunkExtraction,
    build_chunk_user_prompt,
    number_lines,
)
from .redact import redact_text
from .validate import (
    Diagnostic,
    prune_invalid_claims,
    uncovered_anchor_warnings,
    validate_manifest,
)


class FileChange(StrictModel):
    status: Literal["A", "M", "D", "R", "C", "P"]
    path: str
    old_path: str = ""


class FileResult(StrictModel):
    path: str
    status: Literal["ok", "partial", "skipped", "error", "deleted"]
    old_path: str = ""
    file_type: str = ""
    blob_sha: str = ""
    manifest: FileManifest | None = None
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    skipped_reason: str = ""
    model_calls: int = 0


def _merge_class_lists(
    chunks: list[ChunkExtraction],
) -> tuple[list[ClassManifest], list[str]]:
    warnings: list[str] = []
    by_key: dict[tuple[str, int], ClassManifest] = {}
    order: list[tuple[str, int]] = []
    for chunk in chunks:
        for cls in chunk.classes:
            key = (cls.name, cls.declaration.start_line)
            cls.symbol_id = make_symbol_id(
                cls.declaration.file_path,
                "class",
                cls.name,
                cls.declaration.start_line,
            )
            existing = by_key.get(key)
            if existing is None:
                by_key[key] = cls
                order.append(key)
                continue
            if existing.kind != cls.kind or existing.extends != cls.extends:
                warnings.append(
                    f"conflicting duplicate claim for class {cls.name} at line "
                    f"{cls.declaration.start_line}: kind/extends differ; kept first"
                )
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
                merged = list(getattr(existing, coll))
                seen = {
                    (
                        getattr(
                            i,
                            "name",
                            getattr(i, "instance_name", getattr(i, "source_expr", "")),
                        ),
                        i.evidence.start_line,
                    )
                    for i in merged
                }
                for item in getattr(cls, coll):
                    k = (
                        getattr(
                            item,
                            "name",
                            getattr(
                                item, "instance_name", getattr(item, "source_expr", "")
                            ),
                        ),
                        item.evidence.start_line,
                    )
                    if k not in seen:
                        merged.append(item)
                        seen.add(k)
                setattr(existing, coll, merged)
    return [by_key[k] for k in order], warnings


def _dedup_evidenced(items):
    seen = set()
    out = []
    for item in items:
        ev = item.declaration if isinstance(item, DesignUnitInfo) else item.evidence
        key = (
            type(item).__name__,
            getattr(item, "name", getattr(item, "claim", "")),
            getattr(item, "kind", ""),
            getattr(item, "value", ""),
            ev.start_line,
            ev.end_line,
        )
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def merge_chunks(
    file_path: str,
    blob_sha: str,
    file_type: str,
    chunk_ranges: list[tuple[int, int]],
    chunks: list[ChunkExtraction],
) -> tuple[FileManifest, list[str]]:
    classes, merge_warnings = _merge_class_lists(chunks)
    units: list[DesignUnitInfo] = []
    facts: list[BuildFact] = []
    hints: list[DocHint] = []
    warnings: list[str] = []
    package = ""
    for chunk in chunks:
        units.extend(chunk.design_units)
        facts.extend(chunk.build_facts)
        hints.extend(chunk.doc_hints)
        warnings.extend(chunk.warnings)
        if not package and chunk.package:
            package = chunk.package
    for unit in units:
        unit.symbol_id = make_symbol_id(
            unit.declaration.file_path,
            unit.kind,
            unit.name,
            unit.declaration.start_line,
        )
    units = _dedup_evidenced(units)
    facts = _dedup_evidenced(facts)
    hints = _dedup_evidenced(hints)
    manifest = FileManifest(
        file_path=file_path,
        blob_sha=blob_sha,
        file_type=file_type,  # type: ignore[arg-type]
        package=package,
        chunk_ranges=chunk_ranges,
        classes=classes,
        design_units=units,
        build_facts=facts,
        doc_hints=hints,
        extraction_warnings=merge_warnings + warnings,
    )
    return manifest, merge_warnings


def extract_file(
    repo: Path,
    cfg: ProjectConfig,
    model: StructuredModel,
    change: FileChange,
    head_commit: str,
    max_transient_retries: int = 5,
) -> FileResult:
    path = change.path
    if change.status == "D":
        return FileResult(path=path, status="deleted", old_path=change.old_path)
    try:
        blob = gitops.show_blob(repo, head_commit, path)
        blob_sha = gitops.blob_sha(repo, head_commit, path)
    except gitops.GitError as exc:
        return FileResult(
            path=path,
            status="error",
            old_path=change.old_path,
            warnings=[f"git read failed: {exc}"],
        )
    file_type = classify_path(path, cfg.is_doc_hint(path))
    if len(blob) > cfg.max_file_bytes:
        return FileResult(
            path=path,
            status="skipped",
            old_path=change.old_path,
            file_type=file_type,
            blob_sha=blob_sha,
            skipped_reason=f"oversized: {len(blob)} bytes > {cfg.max_file_bytes}",
        )
    if b"\0" in blob[:8192]:
        return FileResult(
            path=path,
            status="skipped",
            old_path=change.old_path,
            file_type=file_type,
            blob_sha=blob_sha,
            skipped_reason="binary content",
        )
    text = blob.decode("utf-8", "replace")
    anchors = scan_anchors(path, file_type, text)
    redacted, redaction_notes = redact_text(text)

    lines = redacted.split("\n")
    chunks, chunk_warnings = chunk_lines(
        lines, cfg.max_chunk_tokens, cfg.chunk_overlap_lines, cfg.chars_per_token
    )
    chunk_ranges = [(c.start_line, c.end_line) for c in chunks]

    def run_extraction(feedback: str) -> tuple[FileManifest, int]:
        chunk_outputs: list[ChunkExtraction] = []
        calls = 0
        for chunk in chunks:
            user = build_chunk_user_prompt(
                path,
                file_type,
                chunk.start_line,
                chunk.end_line,
                chunk.index,
                len(chunks),
                number_lines(chunk.text, chunk.start_line),
                redaction_notes,
                feedback,
            )
            out = with_transient_retry(
                model,
                ChunkExtraction,
                EXTRACTION_SYSTEM_PROMPT,
                user,
                max_transient_retries,
            )
            calls += 1
            chunk_outputs.append(out)
        manifest, _ = merge_chunks(
            path, blob_sha, file_type, chunk_ranges, chunk_outputs
        )
        return manifest, calls

    total_calls = 0
    all_diagnostics: list[Diagnostic] = []
    manifest: FileManifest | None = None
    feedback = ""
    attempts = 1 + cfg.max_validation_retries
    for _attempt in range(attempts):
        try:
            manifest, calls = run_extraction(feedback)
        except (TransientModelError, PermanentModelError) as exc:
            return FileResult(
                path=path,
                status="error",
                old_path=change.old_path,
                file_type=file_type,
                blob_sha=blob_sha,
                warnings=[f"model failure: {type(exc).__name__}: {exc}"],
                model_calls=total_calls,
            )
        total_calls += calls
        all_diagnostics = validate_manifest(manifest, text, anchors, blob_sha)
        errors = [d for d in all_diagnostics if d.severity == "error"]
        if not errors:
            return FileResult(
                path=path,
                status="ok",
                old_path=change.old_path,
                file_type=file_type,
                blob_sha=blob_sha,
                manifest=manifest,
                diagnostics=all_diagnostics,
                warnings=chunk_warnings + redaction_notes,
                model_calls=total_calls,
            )
        feedback = "\n".join(f"- [{d.rule_id}] {d.message}" for d in errors[:50])

    assert manifest is not None
    pruned, dropped = prune_invalid_claims(manifest, text)
    anchor_warnings = uncovered_anchor_warnings(pruned, anchors)
    pruned.extraction_warnings.extend(anchor_warnings)
    pruned.extraction_warnings.append(
        f"PARTIAL: validation failed after {attempts} attempts; "
        f"{dropped} invalid claims dropped; see diagnostics"
    )
    return FileResult(
        path=path,
        status="partial",
        old_path=change.old_path,
        file_type=file_type,
        blob_sha=blob_sha,
        manifest=pruned,
        diagnostics=all_diagnostics,
        warnings=chunk_warnings
        + redaction_notes
        + [f"validation failed after {attempts} attempts; partial manifest retained"],
        model_calls=total_calls,
    )
