import pytest

from docagent.vault.protected_blocks import (
    CANONICAL_EMPTY_BLOCK,
    MalformedProtectedBlock,
    extract_protected_block,
    splice_protected_block,
)

NOTE = """---
type: reference
---
# apb_monitor

## Overview

text

## Engineer Notes

human content with  spacing  

- a list
"""

NOTE_MID = """# t

## Engineer Notes

keep me

## Another Section

after
"""


def test_extract_block_to_eof():
    block = extract_protected_block(NOTE)
    assert block == "## Engineer Notes\n\nhuman content with  spacing  \n\n- a list\n"


def test_extract_block_to_next_h2():
    block = extract_protected_block(NOTE_MID)
    assert block == "## Engineer Notes\n\nkeep me\n\n"


def test_no_block():
    assert extract_protected_block("# t\n\n## Overview\n") is None


def test_duplicate_heading_hard_error():
    with pytest.raises(MalformedProtectedBlock):
        extract_protected_block("## Engineer Notes\n\n## Engineer Notes\n")


def test_heading_in_code_fence_ignored():
    text = "# t\n\n```\n## Engineer Notes\n```\n\n## Engineer Notes\n\nreal\n"
    block = extract_protected_block(text)
    assert block == "## Engineer Notes\n\nreal\n"


def test_splice_preserves_bytes_and_crlf():
    protected = "## Engineer Notes\r\n\rcrlf content  \r\n"
    generated = "# T\n\n## Overview\n\nnew\n\n## Engineer Notes\n"
    out = splice_protected_block(generated, protected)
    assert out.endswith(protected)
    assert "## Overview" in out


def test_splice_into_note_without_block():
    generated = "# T\n\n## Overview\n\ntext\n"
    out = splice_protected_block(generated, None)
    assert out.endswith(CANONICAL_EMPTY_BLOCK)
