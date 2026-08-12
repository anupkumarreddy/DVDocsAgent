from __future__ import annotations

from ..state import SymbolIndex


def wikilink_for(symbol_id: str, display: str, index: SymbolIndex) -> str | None:
    note = index.note_for(symbol_id)
    if not note:
        return None
    target = note[:-3] if note.endswith(".md") else note
    return f"[[{target}|{display}]]"


def related_links(
    symbol_ids: list[str], names: dict[str, str], index: SymbolIndex
) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    for sid in symbol_ids:
        if sid in seen:
            continue
        seen.add(sid)
        link = wikilink_for(sid, names.get(sid, sid.split("::")[2]), index)
        if link:
            lines.append(f"- {link}")
    return lines
