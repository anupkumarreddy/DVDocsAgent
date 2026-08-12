from __future__ import annotations

import json

from pydantic import Field

from ..models import StructuredModel, with_transient_retry
from ..schemas.evidence import Evidence, StrictModel
from ..schemas.manifest import FileManifest
from ..schemas.narration import UMSectionNarration
from .prompts import NARRATION_SYSTEM_PROMPT, build_narration_user_prompt
from .reference import NarrationResult, strip_unsupported, validate_narration_output


class UMJob(StrictModel):
    section: str
    reasons: list[str] = Field(default_factory=list)
    manifests: list[FileManifest] = Field(default_factory=list)
    engineer_notes: str = ""


def um_allowed_citations(job: UMJob) -> list[Evidence]:
    allowed: list[Evidence] = []
    for manifest in job.manifests:
        for cls in manifest.classes:
            from .reference import class_evidences

            allowed.extend(class_evidences(cls))
        allowed.extend(u.declaration for u in manifest.design_units)
        allowed.extend(f.evidence for f in manifest.build_facts)
    seen = set()
    unique = []
    for ev in allowed:
        key = (ev.file_path, ev.start_line, ev.end_line)
        if key not in seen:
            seen.add(key)
            unique.append(ev)
    return unique


def um_allowed_symbol_refs(job: UMJob) -> list[str]:
    return sorted({c.symbol_id for m in job.manifests for c in m.classes})


def run_um_narration(
    model: StructuredModel,
    job: UMJob,
    max_transient_retries: int = 5,
) -> NarrationResult:
    allowed = um_allowed_citations(job)
    allowed_refs = um_allowed_symbol_refs(job)
    job_payload = {
        "type": "user_manual_section",
        "section": job.section,
        "regeneration_reasons": job.reasons,
        "manifests": [m.model_dump(mode="json") for m in job.manifests],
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
    }
    calls = 0
    feedback = ""
    narration: UMSectionNarration | None = None
    for _attempt in range(2):
        user = build_narration_user_prompt(json.dumps(job_payload, indent=1), feedback)
        narration = with_transient_retry(
            model,
            UMSectionNarration,
            NARRATION_SYSTEM_PROMPT,
            user,
            max_transient_retries,
        )
        calls += 1
        problems = validate_narration_output(
            {"body": narration.body},
            narration.citations,
            narration.symbol_refs,
            allowed,
            allowed_refs,
        )
        if not problems:
            return NarrationResult(
                job_key=job.section,
                kind="um",
                ok=True,
                body={"body": narration.body},
                symbol_refs=narration.symbol_refs,
                citations=narration.citations,
                model_calls=calls,
            )
        feedback = "\n".join(f"- {p}" for p in problems[:50])
    assert narration is not None
    cleaned, removed = strip_unsupported({"body": narration.body}, allowed)
    valid_refs = [r for r in narration.symbol_refs if r in allowed_refs]
    return NarrationResult(
        job_key=job.section,
        kind="um",
        ok=False,
        body=cleaned,
        warnings=[f"removed unsupported content after retry: {r}" for r in removed],
        symbol_refs=valid_refs,
        model_calls=calls,
    )
