from __future__ import annotations

import json
from pathlib import Path

from pydantic import Field

from ..schemas.delta import Delta
from ..schemas.evidence import StrictModel

UM_SECTIONS = [
    "Getting Started",
    "Architecture",
    "Testbench Components",
    "Configuration",
    "Testcases",
    "Build & Regression",
    "Use Cases",
]

BUILD_DELTA_KINDS = {"build_change"}
SYMBOL_DELTA_KINDS = {
    "symbol_added",
    "symbol_removed",
    "symbol_moved",
    "symbol_kind_changed",
    "symbol_base_changed",
    "member_change",
}


def affected_um_sections(deltas: list[Delta]) -> dict[str, list[str]]:
    reasons: dict[str, list[str]] = {}

    def add(section: str, reason: str) -> None:
        reasons.setdefault(section, [])
        if reason not in reasons[section]:
            reasons[section].append(reason)

    for d in deltas:
        if d.kind == "build_change":
            add("Getting Started", f"build facts changed in {d.file_path}")
            add("Build & Regression", f"build facts changed in {d.file_path}")
            add("Configuration", f"build-run values changed in {d.file_path}")
        elif d.kind in ("file_added", "file_modified") and _is_build_file(d.file_path):
            add("Getting Started", f"build file changed: {d.file_path}")
            add("Build & Regression", f"build file changed: {d.file_path}")
        elif d.kind == "config_change" or d.details.get("symbol_kind") == "config":
            add("Configuration", f"config change in {d.symbol_id or d.file_path}")
        elif d.kind == "connectivity_change":
            add("Architecture", "verified connectivity changed")
            add("Testbench Components", "verified connectivity changed")
        elif d.kind in SYMBOL_DELTA_KINDS:
            add("Architecture", f"symbol change: {d.summary}")
            add("Testbench Components", f"symbol change: {d.summary}")
        if _is_test_or_sequence(d):
            add("Testcases", f"test/sequence change: {d.summary or d.file_path}")
            add("Use Cases", f"test/sequence change: {d.summary or d.file_path}")
    return reasons


def _is_build_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        name == "Makefile"
        or name.endswith((".mk", ".f", ".sh", ".yaml", ".yml"))
        or ("run" in name and name.endswith(".py"))
        or ("regress" in name and name.endswith(".py"))
    )


def _is_test_or_sequence(d: Delta) -> bool:
    if d.details.get("symbol_kind") in ("test", "sequence"):
        return True
    path_parts = d.file_path.lower().split("/")
    symbol_name = ""
    if "::class::" in d.symbol_id:
        symbol_name = d.symbol_id.split("::class::", 1)[1].split("::", 1)[0]
    text = f"{d.summary} {symbol_name}".lower()
    return (
        "tests" in path_parts
        or "sequences" in path_parts
        or "test" in text
        or "sequence" in text
        or "_seq" in text
    )


def affected_rm_symbols(deltas: list[Delta]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for d in deltas:
        if not d.symbol_id:
            continue
        out.setdefault(d.symbol_id, [])
        if d.summary not in out[d.symbol_id]:
            out[d.symbol_id].append(d.summary or d.kind)
    return out


class NoteDeps(StrictModel):
    sources: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


class DepsIndex(StrictModel):
    notes: dict[str, NoteDeps] = Field(default_factory=dict)


def deps_index_path(vault: Path) -> Path:
    return vault / ".docagent" / "deps.json"


def load_deps_index(vault: Path) -> DepsIndex:
    path = deps_index_path(vault)
    if not path.exists():
        return DepsIndex()
    return DepsIndex.model_validate(json.loads(path.read_text(encoding="utf-8")))


def dump_deps_index(index: DepsIndex) -> str:
    return json.dumps(index.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
