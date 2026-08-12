from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import Field

from .paths import match_any, normalize_repo_path
from .schemas.evidence import StrictModel

DEFAULT_INCLUDE = [
    "**/*.sv",
    "**/*.svh",
    "**/*.f",
    "Makefile",
    "**/*.mk",
    "**/*.sh",
    "**/*run*.py",
    "**/*regress*.py",
    "**/*.yaml",
    "**/*.yml",
]
DEFAULT_DOC_HINTS = ["README*", "docs/**/*.md"]
DEFAULT_EXCLUDE = [".git/**", "build/**", "out/**", "simv*/**"]


class ProjectConfig(StrictModel):
    schema_version: int = 1
    project_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    branch: str
    include: list[str] = Field(default_factory=lambda: list(DEFAULT_INCLUDE))
    doc_hints: list[str] = Field(default_factory=lambda: list(DEFAULT_DOC_HINTS))
    exclude: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    max_file_bytes: Annotated[int, Field(gt=0)] = 1_000_000
    max_chunk_tokens: Annotated[int, Field(gt=0)] = 6000
    chars_per_token: Annotated[int, Field(gt=0)] = 4
    chunk_overlap_lines: Annotated[int, Field(ge=0)] = 20
    max_concurrency: Annotated[int, Field(gt=0)] = 8
    max_validation_retries: Annotated[int, Field(ge=0)] = 2
    deprecation_policy: Literal["archive", "delete"] = "archive"
    rename_redirect: bool = False

    def in_scope(self, path: str) -> bool:
        if match_any(path, self.exclude):
            return False
        return match_any(path, self.include)

    def is_doc_hint(self, path: str) -> bool:
        if match_any(path, self.exclude):
            return False
        return match_any(path, self.doc_hints)


class LocalConfig(StrictModel):
    repo_path: str
    vault_path: str
    provider: Literal["anthropic", "openai"] = "anthropic"
    model: str = "claude-sonnet-4-5"
    api_key_env: str = ""
    base_url: str = ""
    runtime_dir: str = ""
    temperature: float = 0.0
    max_transient_retries: Annotated[int, Field(ge=0)] = 5


def docagent_dir(vault: Path) -> Path:
    return vault / ".docagent"


def project_config_path(vault: Path) -> Path:
    return docagent_dir(vault) / "project.yaml"


def default_runtime_root() -> Path:
    env = os.environ.get("DOCAGENT_RUNTIME_DIR")
    if env:
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "docagent"
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "docagent"


def runtime_dir_for(project_id: str) -> Path:
    return default_runtime_root() / project_id


def local_config_path(runtime_dir: Path) -> Path:
    return runtime_dir / "local.yaml"


def save_project_config(vault: Path, cfg: ProjectConfig) -> None:
    path = project_config_path(vault)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(cfg.model_dump(), sort_keys=False), encoding="utf-8")


def load_project_config(vault: Path) -> ProjectConfig:
    path = project_config_path(vault)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return ProjectConfig.model_validate(data)


def save_local_config(runtime_dir: Path, cfg: LocalConfig) -> None:
    runtime_dir.mkdir(parents=True, exist_ok=True)
    data = cfg.model_dump()
    local_config_path(runtime_dir).write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8"
    )


def load_local_config(runtime_dir: Path) -> LocalConfig:
    path = local_config_path(runtime_dir)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return LocalConfig.model_validate(data)


def find_vault_root(start: Path) -> Path | None:
    current = start.resolve()
    for candidate in [current, *current.parents]:
        if project_config_path(candidate).exists():
            return candidate
    return None


def normalize_change_path(path: str) -> str:
    return normalize_repo_path(path)
