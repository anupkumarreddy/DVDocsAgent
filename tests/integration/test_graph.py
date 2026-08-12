from __future__ import annotations

from pathlib import Path

import pytest

from docagent.config import (
    LocalConfig,
    ProjectConfig,
    save_local_config,
    save_project_config,
)
from docagent.graph import _Runtime, build_graph, make_checkpointer
from docagent.runtime import RunContext, RuntimePaths
from tests.e2e.conftest import run_sync  # noqa: F401
from tests.fake_model import FakeModel
from tests.fixtures.uvn_repo import create_source_repo, create_vault, git


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOCAGENT_RUNTIME_DIR", str(tmp_path / "runtime"))
    repo = create_source_repo(tmp_path)
    vault = create_vault(tmp_path)
    project = ProjectConfig(branch="main", project_id="gproj")
    save_project_config(vault, project)
    git(vault, "add", "-A")
    git(vault, "commit", "-m", "project config")
    runtime_dir = tmp_path / "runtime" / project.project_id
    local = LocalConfig(
        repo_path=str(repo), vault_path=str(vault), provider="anthropic", model="fake"
    )
    save_local_config(runtime_dir, local)
    ctx = RunContext(
        project=project,
        local=local,
        vault=vault,
        repo=repo,
        runtime=RuntimePaths(runtime_dir),
    )
    return ctx, FakeModel()


def _invoke(env, auto_approve: bool, run_id: str = "run-1", forced_scope=None):
    ctx, model = env
    rt = _Runtime(ctx, model)
    saver, conn = make_checkpointer(ctx.runtime.checkpoint_db())
    graph = build_graph(rt, checkpointer=saver)
    config = {"configurable": {"thread_id": run_id}}
    try:
        result = graph.invoke(
            {
                "run_id": run_id,
                "auto_approve": auto_approve,
                "forced_scope": forced_scope or {},
            },
            config=config,
        )
        snap = graph.get_state(config)
        for task in snap.tasks:
            for intr in getattr(task, "interrupts", []) or []:
                value = intr.value if hasattr(intr, "value") else intr
                result = dict(result)
                result["__interrupt__"] = (
                    value if isinstance(value, dict) else {"value": value}
                )
    finally:
        conn.close()
    return result, rt


def test_extraction_fan_in_runs_once(env):
    result, rt = _invoke(env, auto_approve=True)
    assert rt.trace.count("reconcile_manifests") == 1
    assert rt.trace.count("assemble_staging") == 1
    extraction = [t for t in rt.trace if t.startswith("process_file:")]
    assert len(extraction) > 5
    assert result.get("outcome") == "committed"


def test_interrupt_resume_does_not_replay_effects(env):
    ctx, model = env
    result, rt = _invoke(env, auto_approve=False, run_id="run-review")
    assert "__interrupt__" in result
    head_before = git(ctx.vault, "rev-parse", "HEAD")
    calls_before = model.stats.calls
    promote_count = rt.trace.count("promote_and_commit")

    from langgraph.types import Command

    rt2 = _Runtime(ctx, model)
    saver, conn = make_checkpointer(ctx.runtime.checkpoint_db())
    graph = build_graph(rt2, checkpointer=saver)
    try:
        resumed = graph.invoke(
            Command(resume={"approved": True}),
            config={"configurable": {"thread_id": "run-review"}},
        )
    finally:
        conn.close()
    assert resumed.get("outcome") == "committed"
    assert model.stats.calls == calls_before
    assert rt2.trace.count("promote_and_commit") == 1
    assert promote_count == 0
    head_after = git(ctx.vault, "rev-parse", "HEAD")
    assert head_after != head_before
    assert not git(ctx.vault, "status", "--porcelain")


def test_reject_leaves_vault_unchanged(env):
    ctx, model = env
    result, _rt = _invoke(env, auto_approve=False, run_id="run-reject")
    assert "__interrupt__" in result
    head_before = git(ctx.vault, "rev-parse", "HEAD")
    from langgraph.types import Command

    rt2 = _Runtime(ctx, model)
    saver, conn = make_checkpointer(ctx.runtime.checkpoint_db())
    graph = build_graph(rt2, checkpointer=saver)
    try:
        resumed = graph.invoke(
            Command(resume={"approved": False}),
            config={"configurable": {"thread_id": "run-reject"}},
        )
    finally:
        conn.close()
    assert resumed.get("outcome") == "rejected"
    assert resumed.get("exit_code") == 3
    assert git(ctx.vault, "rev-parse", "HEAD") == head_before
    assert not git(ctx.vault, "status", "--porcelain")


def test_second_run_no_changes_makes_no_model_calls(env):
    ctx, model = env
    _invoke(env, auto_approve=True, run_id="run-a")
    calls = model.stats.calls
    head = git(ctx.vault, "rev-parse", "HEAD")
    result, _ = _invoke(env, auto_approve=True, run_id="run-b")
    assert result.get("outcome") == "in_sync"
    assert model.stats.calls == calls
    assert git(ctx.vault, "rev-parse", "HEAD") == head


def test_zero_extraction_jobs_forced_section_no_deadlock(env):
    ctx, model = env
    _invoke(env, auto_approve=True, run_id="run-c")
    result, _rt = _invoke(env, auto_approve=True, run_id="run-d")
    rt2 = _Runtime(ctx, model)
    saver, conn = make_checkpointer(ctx.runtime.checkpoint_db())
    graph = build_graph(rt2, checkpointer=saver)
    try:
        result = graph.invoke(
            {
                "run_id": "run-e",
                "auto_approve": True,
                "forced_scope": {"section": "Configuration"},
            },
            config={"configurable": {"thread_id": "run-e"}},
        )
    finally:
        conn.close()
    assert result.get("outcome") in ("committed", "no_changes")
    assert rt2.trace.count("reconcile_manifests") == 1
    assert rt2.trace.count("assemble_staging") == 1


def test_per_file_failure_isolated_and_retried_next_run(env):
    ctx, model = env
    _invoke(env, auto_approve=True, run_id="run-f")

    monitor = ctx.repo / "uvc/apb/apb_monitor.sv"
    monitor.write_text(monitor.read_text() + "// touched\n")
    git(ctx.repo, "commit", "-am", "touch monitor")
    git(ctx.repo, "add", "-A")

    from docagent.extraction.prompts import ChunkExtraction
    from docagent.models import TransientModelError

    original = model.handler

    def flaky(schema, system, user):
        if schema is ChunkExtraction and "uvc/apb/apb_monitor.sv" in user:
            raise TransientModelError("boom")
        return original(schema, system, user)

    model.handler = flaky
    result, _rt = _invoke(env, auto_approve=True, run_id="run-g")
    assert result.get("exit_code") == 1
    from docagent.state import load_state

    state = load_state(ctx.vault)
    assert "uvc/apb/apb_monitor.sv" in state.pending_files

    model.handler = original
    result2, _ = _invoke(env, auto_approve=True, run_id="run-h")
    assert result2.get("exit_code") == 0
    state = load_state(ctx.vault)
    assert state.pending_files == []
    assert state.last_fully_documented_commit == git(ctx.repo, "rev-parse", "main")
