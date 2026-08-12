from __future__ import annotations

import re
from pathlib import Path

from ..paths import ensure_within
from ..schemas.manifest import FileManifest
from ..state import SymbolIndex
from .protected_blocks import MalformedProtectedBlock, extract_protected_block

_ABS_PATH_RE = re.compile(r"(?<![\w/.-])(?:/Users/|/home/|/tmp/|[A-Za-z]:\\\\)\S+")
_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|token)\b\s*[:=]\s*[A-Za-z0-9._~+/=-]{8,}"
)


class VaultValidationError(Exception):
    pass


def validate_staged_vault(
    staging: Path,
    manifests: dict[str, FileManifest],
    index: SymbolIndex,
) -> list[str]:
    problems: list[str] = []
    seen_notes: dict[str, str] = {}
    for sid, note in index.notes.items():
        if note in seen_notes:
            problems.append(
                f"symbol_index collision: {sid} and {seen_notes[note]} share {note}"
            )
        seen_notes[note] = sid
    for path in sorted(staging.rglob("*")):
        if not path.is_file():
            continue
        ensure_within(staging, path)
        rel = path.relative_to(staging).as_posix()
        if rel.endswith(".md"):
            text = path.read_text(encoding="utf-8")
            try:
                extract_protected_block(text)
            except MalformedProtectedBlock as exc:
                problems.append(f"{rel}: {exc}")
            for m in _ABS_PATH_RE.finditer(text):
                problems.append(f"{rel}: absolute local path leaked: {m.group(0)!r}")
            for _match in _SECRET_RE.finditer(text):
                problems.append(f"{rel}: likely credential material present")
        if rel.endswith(".json"):
            import json

            try:
                json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                problems.append(f"{rel}: invalid JSON: {exc}")
    return problems
