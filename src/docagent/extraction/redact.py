from __future__ import annotations

import re

_PATTERNS = [
    re.compile(
        r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token|"
        r"auth[_-]?token|client[_-]?secret)\b\s*[:=]\s*([\"']?)([^\s\"']+)\2"
    ),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


def redact_text(text: str) -> tuple[str, list[str]]:
    notes: list[str] = []
    out_lines: list[str] = []
    for lineno, line in enumerate(text.split("\n"), start=1):
        new_line = line
        for pattern in _PATTERNS:
            if pattern.search(new_line):
                new_line = pattern.sub(
                    lambda m: (
                        m.group(0).replace(m.group(3), "***REDACTED***")
                        if m.re is _PATTERNS[0] and m.lastindex == 3
                        else "***REDACTED***"
                    ),
                    new_line,
                )
                notes.append(f"redacted likely credential at line {lineno}")
        out_lines.append(new_line)
    return "\n".join(out_lines), notes
