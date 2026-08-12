from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ConfigDict, Field

from .config import LocalConfig, ProjectConfig
from .schemas.evidence import StrictModel


def new_run_id() -> str:
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{ts}-{uuid.uuid4().hex[:8]}"


class RunReport(StrictModel):
    run_id: str
    tool_version: str
    graph_version: str
    schema_version: int
    prompt_version: str
    template_version: str
    branch: str
    head_commit: str = ""
    vault_head_before: str = ""
    vault_head_after: str = ""
    model: str = ""
    provider: str = ""
    discovered_files: list[str] = Field(default_factory=list)
    processed_files: list[str] = Field(default_factory=list)
    skipped_files: dict[str, str] = Field(default_factory=dict)
    failed_files: list[str] = Field(default_factory=list)
    stale_files: list[str] = Field(default_factory=list)
    pending_files: list[str] = Field(default_factory=list)
    deleted_files: list[str] = Field(default_factory=list)
    validation_summary: dict[str, int] = Field(default_factory=dict)
    deltas: list[dict] = Field(default_factory=list)
    regeneration_reasons: dict[str, list[str]] = Field(default_factory=dict)
    model_calls: int = 0
    model_retries: int = 0
    staged_paths: list[str] = Field(default_factory=list)
    committed_paths: list[str] = Field(default_factory=list)
    commit_sha: str = ""
    status: str = "running"
    warnings: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RuntimePaths:
    def __init__(self, root: Path):
        self.root = root

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / run_id

    def staging_dir(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "staging-vault"

    def report_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "report.json"

    def preview_path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / "preview.patch"

    def locks_dir(self) -> Path:
        return self.root / "locks"

    def checkpoint_db(self) -> Path:
        return self.root / "checkpoints.sqlite"


class LockConflictError(Exception):
    pass


class VaultLock:
    def __init__(self, paths: RuntimePaths, vault: Path, run_id: str):
        from .schemas.evidence import short_hash

        self.path = paths.locks_dir() / f"vault-{short_hash(str(vault.resolve()))}.lock"
        self.run_id = run_id
        self.fd: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            holder = ""
            try:
                holder = self.path.read_text(encoding="utf-8")
            except OSError:
                pass
            raise LockConflictError(
                f"vault lock held: {self.path} ({holder.strip()})"
            ) from exc
        os.write(self.fd, f"run_id={self.run_id} pid={os.getpid()}\n".encode())

    def release(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


class RunContext(StrictModel):
    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    project: ProjectConfig
    local: LocalConfig
    vault: Path
    repo: Path
    runtime: RuntimePaths
    run_id: str = Field(default_factory=new_run_id)


def write_report(paths: RuntimePaths, report: RunReport) -> None:
    path = paths.report_path(report.run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2) + "\n", encoding="utf-8"
    )


def read_report(paths: RuntimePaths, run_id: str) -> RunReport:
    path = paths.report_path(run_id)
    return RunReport.model_validate(json.loads(path.read_text(encoding="utf-8")))


def remove_staging(paths: RuntimePaths, run_id: str) -> None:
    staging = paths.staging_dir(run_id)
    if staging.exists():
        shutil.rmtree(staging)
