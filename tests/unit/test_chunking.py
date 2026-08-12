import itertools

from docagent.extraction.chunking import chunk_lines, estimate_tokens


def test_single_chunk_small_file():
    lines = [f"line {i}" for i in range(10)]
    chunks, warnings = chunk_lines(lines, max_tokens=1000)
    assert len(chunks) == 1
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 10
    assert not warnings


def test_chunk_split_and_coverage():
    lines = [f"some code line number {i} with content" for i in range(200)]
    chunks, _warnings = chunk_lines(lines, max_tokens=30, overlap_lines=5)
    assert len(chunks) > 1
    covered = set()
    for c in chunks:
        covered.update(range(c.start_line, c.end_line + 1))
    assert covered == set(range(1, 201))
    for a, b in itertools.pairwise(chunks):
        assert b.start_line <= a.end_line + 1


def test_boundary_preference():
    lines = []
    for i in range(20):
        lines.append(f"class c{i};")
        lines.append("endclass")
        lines.append("")
    chunks, _ = chunk_lines(lines, max_tokens=12, overlap_lines=0)
    for c in chunks:
        first = lines[c.start_line - 1]
        assert first.startswith("class") or first == "" or first.startswith("endclass")


def test_oversized_line_warns_not_truncates():
    big = "x" * 5000
    chunks, warnings = chunk_lines(["a", big, "b"], max_tokens=10, overlap_lines=0)
    assert warnings
    joined = "\n".join(c.text for c in chunks)
    assert big in joined


def test_estimate_tokens_monotonic():
    assert estimate_tokens("abcd", 4) >= 1
    assert estimate_tokens("a" * 400, 4) >= 100
