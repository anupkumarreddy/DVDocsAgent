from __future__ import annotations

import json

from ..extraction.extract import FileChange
from ..schemas.delta import Delta
from ..schemas.manifest import ClassManifest, FileManifest


def _norm(value) -> str:
    data = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
    return json.dumps(data, sort_keys=True)


def _norm_class(cls: ClassManifest) -> str:
    data = cls.model_dump(mode="json")
    for key, val in data.items():
        if isinstance(val, list) and key not in ("extraction_warnings",):
            data[key] = sorted(val, key=lambda v: json.dumps(v, sort_keys=True))
    return json.dumps(data, sort_keys=True)


def _symbol_map(manifest: FileManifest) -> dict[str, ClassManifest]:
    return {c.symbol_id: c for c in manifest.classes}


def compute_deltas(
    previous: dict[str, FileManifest],
    current: dict[str, FileManifest],
    changes: list[FileChange],
    rename_carried: dict[str, str] | None = None,
) -> list[Delta]:
    rename_carried = rename_carried or {}
    deltas: list[Delta] = []
    for change in changes:
        kind_map = {
            "A": "file_added",
            "M": "file_modified",
            "D": "file_deleted",
            "R": "file_renamed",
            "C": "file_copied",
            "P": "file_modified",
        }
        details = {}
        if change.old_path:
            details["old_path"] = change.old_path
        deltas.append(
            Delta(
                kind=kind_map[change.status],  # type: ignore[arg-type]
                file_path=change.path,
                summary=f"{change.status} {change.path}",
                details=details,
            )
        )

    for path in sorted(set(previous) | set(current)):
        prev = previous.get(path)
        cur = current.get(path)
        if prev is None or cur is None:
            continue
        if prev.blob_sha == cur.blob_sha:
            if _manifest_semantic_differs(prev, cur):
                deltas.append(
                    Delta(
                        kind="model_nondeterminism",
                        file_path=path,
                        summary=f"same blob {prev.blob_sha[:12]} produced a "
                        f"materially different manifest",
                        requires_review=True,
                    )
                )
            continue
        deltas.extend(_diff_file(prev, cur))

    for old_id, new_id in rename_carried.items():
        deltas.append(
            Delta(
                kind="symbol_moved",
                symbol_id=new_id,
                summary="symbol carried across rename",
                details={"old_symbol_id": old_id},
            )
        )

    prev_ids = {sid for m in previous.values() for sid in _symbol_map(m)}
    cur_ids = {sid for m in current.values() for sid in _symbol_map(m)}
    carried_old = set(rename_carried)
    carried_new = set(rename_carried.values())
    for sid in sorted(prev_ids - cur_ids - carried_old):
        path = _find_symbol_path(previous, sid)
        deltas.append(
            Delta(
                kind="symbol_removed",
                symbol_id=sid,
                file_path=path,
                summary=f"symbol removed: {sid}",
            )
        )
    for sid in sorted(cur_ids - prev_ids - carried_new):
        path = _find_symbol_path(current, sid)
        deltas.append(
            Delta(
                kind="symbol_added",
                symbol_id=sid,
                file_path=path,
                summary=f"symbol added: {sid}",
            )
        )

    return deltas


def _find_symbol_path(manifests: dict[str, FileManifest], sid: str) -> str:
    for path, m in manifests.items():
        if sid in _symbol_map(m):
            return path
    return ""


def _deep_sort(value):
    if isinstance(value, dict):
        return {k: _deep_sort(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted(
            (_deep_sort(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True)
        )
    return value


def _manifest_semantic_differs(prev: FileManifest, cur: FileManifest) -> bool:
    a = prev.model_dump(mode="json")
    b = cur.model_dump(mode="json")
    for d in (a, b):
        d.pop("extraction_warnings", None)
        d.pop("chunk_ranges", None)
    return _deep_sort(a) != _deep_sort(b)


def _diff_file(prev: FileManifest, cur: FileManifest) -> list[Delta]:
    deltas: list[Delta] = []
    prev_syms = _symbol_map(prev)
    cur_syms = _symbol_map(cur)
    for sid in sorted(set(prev_syms) & set(cur_syms)):
        a, b = prev_syms[sid], cur_syms[sid]
        if a.kind != b.kind:
            deltas.append(
                Delta(
                    kind="symbol_kind_changed",
                    file_path=cur.file_path,
                    symbol_id=sid,
                    summary=f"{b.name}: kind {a.kind} -> {b.kind}",
                )
            )
        if a.extends != b.extends:
            deltas.append(
                Delta(
                    kind="symbol_base_changed",
                    file_path=cur.file_path,
                    symbol_id=sid,
                    summary=f"{b.name}: extends {a.extends!r} -> {b.extends!r}",
                    details={"old": a.extends, "new": b.extends},
                )
            )
        changed_colls = [
            coll
            for coll in (
                "fields",
                "methods",
                "config_db",
                "ports",
                "connect_calls",
                "overrides",
                "phases",
                "subcomponents",
                "sequences_started",
                "macros",
            )
            if _coll_key(getattr(a, coll)) != _coll_key(getattr(b, coll))
        ]
        if changed_colls:
            kind = (
                "config_change"
                if set(changed_colls) == {"config_db"}
                else "member_change"
            )
            deltas.append(
                Delta(
                    kind=kind,
                    file_path=cur.file_path,
                    symbol_id=sid,
                    summary=f"{b.name}: changed {', '.join(changed_colls)}",
                    details={
                        "collections": ",".join(changed_colls),
                        "symbol_kind": b.kind,
                    },
                )
            )
    prev_units = {u.symbol_id: u for u in prev.design_units}
    cur_units = {u.symbol_id: u for u in cur.design_units}
    if set(prev_units) != set(cur_units):
        deltas.append(
            Delta(
                kind="member_change",
                file_path=cur.file_path,
                summary="design units changed",
            )
        )
    prev_facts = _coll_key(prev.build_facts)
    cur_facts = _coll_key(cur.build_facts)
    if prev_facts != cur_facts:
        deltas.append(
            Delta(
                kind="build_change",
                file_path=cur.file_path,
                summary="build facts changed",
            )
        )
    return deltas


def _coll_key(items) -> str:
    return json.dumps(
        sorted(
            (i.model_dump(mode="json") for i in items),
            key=lambda v: json.dumps(v, sort_keys=True),
        ),
        sort_keys=True,
    )
