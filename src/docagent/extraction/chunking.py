from __future__ import annotations

import re

from ..schemas.evidence import StrictModel


class Chunk(StrictModel):
    index: int
    start_line: int
    end_line: int
    text: str


_BOUNDARY_RE = re.compile(
    r"^\s*(endclass|endfunction|endtask|endpackage|endinterface|endmodule|"
    r"endconstraint|endgroup)\b"
)


def estimate_tokens(text: str, chars_per_token: int = 4) -> int:
    return max(1, (len(text) + chars_per_token - 1) // chars_per_token)


def chunk_lines(
    lines: list[str],
    max_tokens: int,
    overlap_lines: int = 20,
    chars_per_token: int = 4,
) -> tuple[list[Chunk], list[str]]:
    warnings: list[str] = []
    if not lines:
        return [Chunk(index=0, start_line=1, end_line=1, text="")], warnings
    chunks: list[Chunk] = []
    start = 0
    n = len(lines)
    while start < n:
        budget = max_tokens * chars_per_token
        end = start
        size = 0
        last_boundary = -1
        while end < n:
            line_len = len(lines[end]) + 1
            if size + line_len > budget and end > start:
                break
            if size + line_len > budget and end == start:
                warnings.append(
                    f"line {end + 1} alone exceeds chunk budget "
                    f"({line_len} bytes); included whole"
                )
            size += line_len
            if _BOUNDARY_RE.match(lines[end]) or not lines[end].strip():
                last_boundary = end
            end += 1
        if (
            end < n
            and last_boundary >= start
            and last_boundary > start + (end - start) // 2
        ):
            end = last_boundary + 1
        text = "\n".join(lines[start:end])
        chunks.append(
            Chunk(index=len(chunks), start_line=start + 1, end_line=end, text=text)
        )
        if end >= n:
            break
        start = max(end - overlap_lines, start + 1)
        if chunks[-1].end_line <= chunks[-1].start_line:
            start = end
    return chunks, warnings
