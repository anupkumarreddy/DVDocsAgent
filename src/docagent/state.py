from __future__ import annotations

import json
from pathlib import Path

from pydantic import Field

from . import STATE_SCHEMA_VERSION
from .schemas.evidence import StrictModel
from .schemas.manifest import FileManifest

MAX_RECENT_RUNS = 20


class DeprecationEntry(StrictModel):
    symbol_id: str
    note_path: str = ""
    file_path: str = ""
    removed_commit: str
    first_missing_run_id: str


class RunSummary(StrictModel):
    run_id: str
    head_commit: str
    status: str
    warnings: int = 0


class StateModel(StrictModel):
    schema_version: int = STATE_SCHEMA_VERSION
    last_scanned_commit: str | None = None
    last_fully_documented_commit: str | None = None
    last_attempted_commit: str | None = None
    pending_files: list[str] = Field(default_factory=list)
    deprecation_pending: dict[str, DeprecationEntry] = Field(default_factory=dict)
    last_run_id: str | None = None
    recent_runs: list[RunSummary] = Field(default_factory=list)

    def record_run(self, run: RunSummary) -> None:
        self.last_run_id = run.run_id
        self.recent_runs.append(run)
        self.recent_runs = self.recent_runs[-MAX_RECENT_RUNS:]


def state_path(vault: Path) -> Path:
    return vault / ".docagent" / "state.json"


def load_state(vault: Path) -> StateModel:
    path = state_path(vault)
    if not path.exists():
        return StateModel()
    data = json.loads(path.read_text(encoding="utf-8"))
    version = data.get("schema_version", 0)
    if version > STATE_SCHEMA_VERSION:
        raise ValueError(
            f"state.json schema_version {version} newer than supported "
            f"{STATE_SCHEMA_VERSION}; upgrade docagent"
        )
    if version < STATE_SCHEMA_VERSION:
        data = _migrate_state(data, version)
    return StateModel.model_validate(data)


def _migrate_state(data: dict, from_version: int) -> dict:
    data = dict(data)
    data["schema_version"] = STATE_SCHEMA_VERSION
    return data


def dump_state(state: StateModel) -> str:
    return json.dumps(state.model_dump(mode="json"), indent=2, sort_keys=False) + "\n"


class SymbolIndex(StrictModel):
    notes: dict[str, str] = Field(default_factory=dict)

    def note_for(self, symbol_id: str) -> str | None:
        return self.notes.get(symbol_id)

    def by_note(self) -> dict[str, str]:
        return {note: sid for sid, note in self.notes.items()}


def symbol_index_path(vault: Path) -> Path:
    return vault / ".docagent" / "symbol_index.json"


def load_symbol_index(vault: Path) -> SymbolIndex:
    path = symbol_index_path(vault)
    if not path.exists():
        return SymbolIndex()
    return SymbolIndex.model_validate(json.loads(path.read_text(encoding="utf-8")))


def dump_symbol_index(index: SymbolIndex) -> str:
    return json.dumps(index.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


def manifest_rel_path(file_path: str) -> str:
    return f".docagent/manifests/{file_path}.json"


class ManifestStore:
    def __init__(self, vault: Path):
        self.root = vault / ".docagent" / "manifests"

    def load_all(self) -> dict[str, FileManifest]:
        result: dict[str, FileManifest] = {}
        if not self.root.exists():
            return result
        for path in sorted(self.root.rglob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            manifest = FileManifest.model_validate(data)
            result[manifest.file_path] = manifest
        return result

    def dump(self, manifest: FileManifest) -> str:
        return (
            json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=False)
            + "\n"
        )
