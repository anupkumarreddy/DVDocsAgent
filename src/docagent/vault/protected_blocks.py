from __future__ import annotations

import re

PROTECTED_HEADING = "## Engineer Notes"
CANONICAL_EMPTY_BLOCK = "## Engineer Notes\n"


class MalformedProtectedBlock(Exception):
    pass


def _line_starts(text: str):
    starts = []
    pos = 0
    for line in text.splitlines(keepends=True):
        starts.append((pos, line))
        pos += len(line)
    if not text or (text and not text.endswith(("\n", "\r")) and starts):
        pass
    return starts


def _h2_positions(text: str, heading: str) -> list[int]:
    positions: list[int] = []
    in_fence = False
    fence_marker = ""
    pos = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        fence_match = re.match(r"^(```+|~~~+)", stripped)
        if fence_match:
            marker = fence_match.group(1)[0] * 3
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                in_fence = False
        if not in_fence and re.match(rf"^{re.escape(heading)}\s*$", stripped):
            positions.append(pos)
        pos += len(line)
    return positions


def _next_h2(text: str, from_pos: int) -> int | None:
    in_fence = False
    fence_marker = ""
    pos = 0
    for line in text.splitlines(keepends=True):
        if pos <= from_pos:
            pos += len(line)
            continue
        stripped = line.strip()
        fence_match = re.match(r"^(```+|~~~+)", stripped)
        if fence_match:
            marker = fence_match.group(1)[0] * 3
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                in_fence = False
        if not in_fence and re.match(r"^##\s+\S", stripped):
            return pos
        pos += len(line)
    return None


def extract_protected_block(text: str) -> str | None:
    positions = _h2_positions(text, PROTECTED_HEADING)
    if not positions:
        return None
    if len(positions) > 1:
        raise MalformedProtectedBlock(
            f"duplicate protected heading {PROTECTED_HEADING!r}"
        )
    start = positions[0]
    end = _next_h2(text, start)
    return text[start:end] if end is not None else text[start:]


def splice_protected_block(generated: str, protected: str | None) -> str:
    block = protected if protected is not None else CANONICAL_EMPTY_BLOCK
    positions = _h2_positions(generated, PROTECTED_HEADING)
    if not positions:
        base = generated if generated.endswith("\n") else generated + "\n"
        return base + block
    start = positions[0]
    end = _next_h2(generated, start)
    if end is None:
        return generated[:start] + block
    return generated[:start] + block + generated[end:]
