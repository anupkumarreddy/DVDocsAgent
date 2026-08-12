from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from .schemas.evidence import short_hash


class PathSafetyError(Exception):
    pass


def normalize_repo_path(path: str) -> str:
    if "\0" in path:
        raise PathSafetyError(f"NUL byte in path: {path!r}")
    p = path.replace("\\", "/")
    pure = PurePosixPath(p)
    if pure.is_absolute():
        raise PathSafetyError(f"absolute path rejected: {path!r}")
    parts: list[str] = []
    for part in pure.parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise PathSafetyError(f"path escapes root: {path!r}")
        parts.append(part)
    if not parts:
        raise PathSafetyError(f"empty path rejected: {path!r}")
    return "/".join(parts)


def ensure_within(root: Path, candidate: Path) -> Path:
    root_resolved = root.resolve()
    resolved = candidate.resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise PathSafetyError(f"path escapes root {root}: {candidate}")
    return resolved


_SANITIZE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_component(name: str) -> str:
    cleaned = _SANITIZE_RE.sub("_", name).strip("._")
    return cleaned or "unnamed"


def allocate_note_path(index: dict[str, str], desired: str, symbol_id: str) -> str:
    taken_by = {sid: p for sid, p in index.items()}
    existing = set(taken_by.values())
    if desired not in existing:
        return desired
    if index.get(symbol_id) == desired:
        return desired
    suffix = short_hash(symbol_id)
    stem, dot, ext = desired.rpartition(".")
    candidate = f"{stem}-{suffix}{dot}{ext}" if dot else f"{desired}-{suffix}"
    while candidate in existing:
        suffix = short_hash(symbol_id + suffix)
        candidate = f"{stem}-{suffix}{dot}{ext}" if dot else f"{desired}-{suffix}"
    return candidate


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    i = 0
    out = []
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if pattern[i : i + 2] == "**":
                if pattern[i : i + 3] == "**/":
                    out.append("(?:.*/)?")
                    i += 3
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = pattern.find("]", i)
            if j == -1:
                out.append(re.escape(c))
                i += 1
            else:
                out.append(pattern[i : j + 1])
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def match_any(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)
