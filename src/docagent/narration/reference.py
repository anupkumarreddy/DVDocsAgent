from __future__ import annotations

import json
import re

from pydantic import Field

from ..models import StructuredModel, with_transient_retry
from ..schemas.connectivity import ConnectivityGraph
from ..schemas.evidence import Evidence, StrictModel
from ..schemas.manifest import ClassManifest
from ..schemas.narration import RMNarration
from .prompts import NARRATION_SYSTEM_PROMPT, build_narration_user_prompt

_CITATION_RE = re.compile(r"\[([\w./-]+\.(?:sv|svh|f|mk|sh|py|yaml|yml|md)):(\d+)\]")
_IDENT_RE = re.compile(r"`[^`]+`")
NEEDS_VERIFICATION = "Needs verification"


class RMJob(StrictModel):
    symbol_id: str
    note_path: str
    manifest: ClassManifest
    package: str = ""
    delta_summaries: list[str] = Field(default_factory=list)
    engineer_notes: str = ""
    stale: bool = False
    deprecated: bool = False
    removal_note: str = ""


class NarrationResult(StrictModel):
    job_key: str
    kind: str
    ok: bool
    body: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    symbol_refs: list[str] = Field(default_factory=list)
    citations: list[Evidence] = Field(default_factory=list)
    model_calls: int = 0


def class_evidences(cls: ClassManifest) -> list[Evidence]:
    out = [cls.declaration]
    for coll in (
        cls.macros,
        cls.fields,
        cls.methods,
        cls.config_db,
        cls.ports,
        cls.connect_calls,
        cls.overrides,
        cls.phases,
        cls.subcomponents,
        cls.sequences_started,
    ):
        out.extend(i.evidence for i in coll)
    return out


def rm_allowed_citations(
    cls: ClassManifest, connectivity: ConnectivityGraph
) -> list[Evidence]:
    allowed = list(class_evidences(cls))
    for edge in connectivity.hierarchy:
        if edge.parent_symbol_id == cls.symbol_id:
            allowed.extend(edge.evidence)
    for conn in connectivity.connections:
        if conn.owner_symbol_id == cls.symbol_id or any(
            r.symbol_id == cls.symbol_id for r in conn.resolved_endpoints
        ):
            allowed.extend(conn.evidence)
    seen = set()
    unique = []
    for ev in allowed:
        key = (ev.file_path, ev.start_line, ev.end_line)
        if key not in seen:
            seen.add(key)
            unique.append(ev)
    return unique


def rm_allowed_symbol_refs(
    connectivity: ConnectivityGraph, symbol_id: str
) -> list[str]:
    refs: set[str] = set()
    for conn in connectivity.connections:
        if conn.owner_symbol_id == symbol_id:
            refs.update(r.symbol_id for r in conn.resolved_endpoints)
        elif any(r.symbol_id == symbol_id for r in conn.resolved_endpoints):
            refs.add(conn.owner_symbol_id)
    return sorted(refs)


def _citation_ok(file_path: str, line: int, allowed: list[Evidence]) -> bool:
    return any(
        ev.file_path == file_path and ev.start_line <= line <= ev.end_line
        for ev in allowed
    )


def validate_narration_output(
    bodies: dict[str, str],
    citations: list[Evidence],
    symbol_refs: list[str],
    allowed: list[Evidence],
    allowed_refs: list[str],
) -> list[str]:
    problems: list[str] = []
    allowed_keys = {(e.file_path, e.start_line, e.end_line) for e in allowed}
    for ev in citations:
        if (ev.file_path, ev.start_line, ev.end_line) not in allowed_keys:
            problems.append(
                f"citation {ev.file_path}:{ev.start_line}-{ev.end_line} is not in "
                f"the allowed evidence set"
            )
    for ref in symbol_refs:
        if ref not in allowed_refs:
            problems.append(f"symbol_ref {ref!r} is not an allowed reference")
    for section, body in bodies.items():
        for m in _CITATION_RE.finditer(body):
            if not _citation_ok(m.group(1), int(m.group(2)), allowed):
                problems.append(
                    f"{section}: prose citation [{m.group(1)}:{m.group(2)}] does not "
                    f"map to accepted evidence"
                )
    return problems


def strip_unsupported(
    bodies: dict[str, str], allowed: list[Evidence]
) -> tuple[dict[str, str], list[str]]:
    removed: list[str] = []
    out: dict[str, str] = {}
    for section, body in bodies.items():
        kept_lines: list[str] = []
        flagged: list[str] = []
        for line in body.split("\n"):
            bad = False
            for m in _CITATION_RE.finditer(line):
                if not _citation_ok(m.group(1), int(m.group(2)), allowed):
                    bad = True
            if bad:
                removed.append(f"{section}: {line.strip()[:120]}")
                flagged.append(line.strip())
            else:
                kept_lines.append(line)
        cleaned = "\n".join(kept_lines).strip()
        if flagged:
            cleaned = (
                cleaned
                + "\n\n"
                + NEEDS_VERIFICATION
                + ":\n"
                + "\n".join(f"- {f}" for f in flagged)
            ).strip()
        out[section] = cleaned
    return out, removed


def run_rm_narration(
    model: StructuredModel,
    job: RMJob,
    connectivity: ConnectivityGraph,
    max_transient_retries: int = 5,
) -> NarrationResult:
    allowed = rm_allowed_citations(job.manifest, connectivity)
    allowed_refs = rm_allowed_symbol_refs(connectivity, job.symbol_id)
    job_payload = {
        "type": "reference_note",
        "symbol_id": job.symbol_id,
        "note_path": job.note_path,
        "class_manifest": job.manifest.model_dump(mode="json"),
        "package": job.package,
        "deltas": job.delta_summaries,
        "connectivity_candidates": _connectivity_excerpt(job.symbol_id, connectivity),
        "ALLOWED_CITATIONS": [
            {
                "file_path": e.file_path,
                "start_line": e.start_line,
                "end_line": e.end_line,
            }
            for e in allowed
        ],
        "ALLOWED_SYMBOL_REFS": allowed_refs,
        "engineer_notes_untrusted": job.engineer_notes,
        "stale": job.stale,
        "deprecated": job.deprecated,
    }
    sections = (
        "overview",
        "members",
        "methods",
        "configuration",
        "overrides",
        "connectivity",
        "usage_notes",
    )
    calls = 0
    feedback = ""
    narration: RMNarration | None = None
    for _attempt in range(2):
        user = build_narration_user_prompt(json.dumps(job_payload, indent=1), feedback)
        narration = with_transient_retry(
            model, RMNarration, NARRATION_SYSTEM_PROMPT, user, max_transient_retries
        )
        calls += 1
        problems = validate_narration_output(
            {s: getattr(narration, s) for s in sections},
            narration.citations,
            narration.symbol_refs,
            allowed,
            allowed_refs,
        )
        if not problems:
            return NarrationResult(
                job_key=job.symbol_id,
                kind="rm",
                ok=True,
                body={s: getattr(narration, s) for s in sections},
                symbol_refs=narration.symbol_refs,
                citations=narration.citations,
                model_calls=calls,
            )
        feedback = "\n".join(f"- {p}" for p in problems[:50])
    assert narration is not None
    bodies = {s: getattr(narration, s) for s in sections}
    cleaned, removed = strip_unsupported(bodies, allowed)
    valid_refs = [r for r in narration.symbol_refs if r in allowed_refs]
    valid_citations = [
        c
        for c in narration.citations
        if (c.file_path, c.start_line, c.end_line)
        in {(e.file_path, e.start_line, e.end_line) for e in allowed}
    ]
    return NarrationResult(
        job_key=job.symbol_id,
        kind="rm",
        ok=False,
        body=cleaned,
        warnings=[f"removed unsupported content after retry: {r}" for r in removed],
        symbol_refs=valid_refs,
        citations=valid_citations,
        model_calls=calls,
    )


def _connectivity_excerpt(symbol_id: str, connectivity: ConnectivityGraph) -> dict:
    hierarchy = [
        e.model_dump(mode="json")
        for e in connectivity.hierarchy
        if e.parent_symbol_id == symbol_id
    ]
    connections = [
        c.model_dump(mode="json")
        for c in connectivity.connections
        if c.owner_symbol_id == symbol_id
        or any(r.symbol_id == symbol_id for r in c.resolved_endpoints)
    ]
    return {"hierarchy": hierarchy, "connections": connections}
