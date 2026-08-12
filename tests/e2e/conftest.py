from __future__ import annotations

from pathlib import Path

import pytest

from docagent.config import (
    LocalConfig,
    ProjectConfig,
    save_local_config,
    save_project_config,
)
from docagent.runtime import RunContext, RuntimePaths
from tests.fake_model import FakeModel
from tests.fixtures.uvn_repo import create_source_repo, create_vault, git


@pytest.fixture
def e2e_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOCAGENT_RUNTIME_DIR", str(tmp_path / "runtime"))
    repo = create_source_repo(tmp_path)
    vault = create_vault(tmp_path)
    project = ProjectConfig(branch="main", project_id="testproj")
    save_project_config(vault, project)
    git(vault, "add", "-A")
    git(vault, "commit", "-m", "project config")
    runtime_dir = tmp_path / "runtime" / project.project_id
    local = LocalConfig(
        repo_path=str(repo),
        vault_path=str(vault),
        provider="anthropic",
        model="fake",
    )
    save_local_config(runtime_dir, local)
    ctx = RunContext(
        project=project,
        local=local,
        vault=vault,
        repo=repo,
        runtime=RuntimePaths(runtime_dir),
    )
    model = FakeModel()
    return type(
        "Env",
        (),
        {
            "repo": repo,
            "vault": vault,
            "ctx": ctx,
            "model": model,
            "tmp": tmp_path,
        },
    )()


def run_sync(env, yes: bool = True, forced_scope: dict | None = None, run_id=None):
    from docagent.cli import _run_sync
    from docagent.runtime import new_run_id

    rid = run_id or new_run_id()
    code = _run_sync(env.ctx, env.model, yes, forced_scope=forced_scope, run_id=rid)
    return rid, code


def resume_run(env, run_id: str, approve: bool):
    from langgraph.types import Command

    from docagent.cli import _invoke

    return _invoke(env.ctx, env.model, Command(resume={"approved": approve}), run_id)
