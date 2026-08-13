from __future__ import annotations

from pydantic import Field

from ..extraction.extract import FileResult
from ..schemas.evidence import StrictModel
from ..schemas.manifest import FileManifest
from ..state import DeprecationEntry, StateModel


class RenameMatch(StrictModel):
    old_path: str
    new_path: str
    old_symbol_id: str
    new_symbol_id: str
    note_path: str = ""


class ReconcileResult(StrictModel):
    manifests: dict[str, FileManifest] = Field(default_factory=dict)
    stale_files: list[str] = Field(default_factory=list)
    deleted_files: list[str] = Field(default_factory=list)
    rename_matches: list[RenameMatch] = Field(default_factory=list)
    pending_files: list[str] = Field(default_factory=list)
    failed_files: list[str] = Field(default_factory=list)
    newly_deprecated: list[DeprecationEntry] = Field(default_factory=list)
    archive_ready: list[DeprecationEntry] = Field(default_factory=list)
    deprecation_resurrected: list[str] = Field(default_factory=list)


def _manifest_symbols(manifest: FileManifest) -> dict[str, tuple[str, str, str]]:
    out = {}
    for cls in manifest.classes:
        out[cls.symbol_id] = (cls.name, cls.kind, cls.declaration.quote)
    for unit in manifest.design_units:
        out[unit.symbol_id] = (unit.name, unit.kind, unit.declaration.quote)
    return out


def reconcile(
    previous: dict[str, FileManifest],
    results: list[FileResult],
    state: StateModel,
    run_id: str,
    head_commit: str,
) -> ReconcileResult:
    out = ReconcileResult()
    manifests = dict(previous)
    for result in results:
        if result.status == "deleted":
            manifests.pop(result.path, None)
            out.deleted_files.append(result.path)
        elif result.status in ("ok",) and result.manifest is not None:
            if result.old_path:
                manifests.pop(result.old_path, None)
            manifests[result.path] = result.manifest
        elif result.status == "partial" and result.manifest is not None:
            manifests[result.path] = result.manifest
            out.pending_files.append(result.path)
            out.failed_files.append(result.path)
        elif result.status == "error":
            out.failed_files.append(result.path)
            out.pending_files.append(result.path)
            if result.path in manifests:
                out.stale_files.append(result.path)
        elif result.status == "skipped":
            if result.path in manifests:
                out.stale_files.append(result.path)

    for result in results:
        if result.status not in ("ok", "partial") or result.manifest is None:
            continue
        if not result.old_path:
            continue
        old_manifest = previous.get(result.old_path)
        if old_manifest is None:
            continue
        old_symbols = _manifest_symbols(old_manifest)
        new_symbols = _manifest_symbols(result.manifest)
        matches: list[tuple[str, str]] = []
        ambiguous = False
        for new_id, (name, kind, quote) in new_symbols.items():
            candidates = [
                old_id
                for old_id, (oname, okind, oquote) in old_symbols.items()
                if oname == name and okind == kind
            ]
            exact = [c for c in candidates if old_symbols[c][2] == quote]
            if len(exact) == 1:
                matches.append((exact[0], new_id))
            elif len(exact) > 1 or len(candidates) > 1:
                ambiguous = True
        if ambiguous:
            out.rename_matches.clear()
        else:
            for old_id, new_id in matches:
                out.rename_matches.append(
                    RenameMatch(
                        old_path=result.old_path,
                        new_path=result.path,
                        old_symbol_id=old_id,
                        new_symbol_id=new_id,
                    )
                )

    prev_symbols: dict[str, str] = {}
    for path, manifest in previous.items():
        if path in {r.path for r in results if r.status in ("error", "skipped")}:
            continue
        for sid in _manifest_symbols(manifest):
            prev_symbols[sid] = path
    new_all: dict[str, str] = {}
    for path, manifest in manifests.items():
        if path in out.stale_files:
            continue
        for sid in _manifest_symbols(manifest):
            new_all[sid] = path
    carried = {m.old_symbol_id for m in out.rename_matches}
    stale_paths = set(out.stale_files)
    for sid, path in prev_symbols.items():
        if sid in new_all or sid in carried:
            continue
        existing = state.deprecation_pending.get(sid)
        if existing is None:
            out.newly_deprecated.append(
                DeprecationEntry(
                    symbol_id=sid,
                    file_path=path,
                    removed_commit=head_commit,
                    first_missing_run_id=run_id,
                )
            )
        else:
            out.archive_ready.append(existing)
    for sid, entry in state.deprecation_pending.items():
        if sid in new_all or sid in carried or sid in prev_symbols:
            continue
        if entry.file_path and entry.file_path in stale_paths:
            continue
        if not any(e.symbol_id == sid for e in out.archive_ready):
            out.archive_ready.append(entry)

    for sid in list(state.deprecation_pending):
        if sid in new_all:
            out.deprecation_resurrected.append(sid)

    for m in out.rename_matches:
        prev_entry = state.deprecation_pending.get(m.old_symbol_id)
        if prev_entry is not None:
            out.deprecation_resurrected.append(m.old_symbol_id)

    out.manifests = manifests
    out.pending_files = sorted(set(out.pending_files))
    out.stale_files = sorted(set(out.stale_files))
    out.failed_files = sorted(set(out.failed_files))
    out.deleted_files = sorted(set(out.deleted_files))
    return out
