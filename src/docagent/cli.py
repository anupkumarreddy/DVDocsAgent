from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Never

import typer
from langgraph.types import Command

from . import gitops
from .config import (
    LocalConfig,
    ProjectConfig,
    find_vault_root,
    load_local_config,
    load_project_config,
    runtime_dir_for,
    save_local_config,
    save_project_config,
)
from .extraction.anchors import scan_anchors
from .extraction.classify import classify_path
from .extraction.extract import FileChange, extract_file
from .graph import (
    GraphFailure,
    _Runtime,
    build_graph,
    compute_changes,
    make_checkpointer,
)
from .models import LangChainStructuredModel, PermanentModelError, StructuredModel
from .runtime import RunContext, RuntimePaths, read_report
from .state import ManifestStore, load_state, load_symbol_index

app = typer.Typer(
    name="docagent",
    help="Maintain an Obsidian documentation vault for a SystemVerilog/UVM repository.",
    no_args_is_help=True,
)

EXIT_OK = 0
EXIT_WARNINGS = 1
EXIT_FAILURE = 2
EXIT_REJECTED = 3
EXIT_STALE = 4


def _die(message: str, code: int = EXIT_FAILURE) -> Never:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code)


def _load_ctx(vault: Path | None) -> RunContext:
    vault_root = vault or find_vault_root(Path.cwd())
    if vault_root is None:
        _die(
            "not inside a docagent vault (no .docagent/project.yaml found); "
            "pass --vault or run `docagent init`"
        )
    vault_root = vault_root.resolve()
    project = load_project_config(vault_root)
    runtime_dir = runtime_dir_for(project.project_id)
    try:
        local = load_local_config(runtime_dir)
    except FileNotFoundError:
        _die(
            f"local config missing at {runtime_dir / 'local.yaml'}; run `docagent init`"
        )
    return RunContext(
        project=project,
        local=local,
        vault=vault_root,
        repo=Path(local.repo_path),
        runtime=RuntimePaths(runtime_dir),
    )


def _make_model(local: LocalConfig) -> StructuredModel:
    try:
        return LangChainStructuredModel(local)
    except PermanentModelError as exc:
        _die(str(exc))


def _invoke(ctx: RunContext, model: StructuredModel, payload, thread_id: str):
    rt = _Runtime(ctx, model)
    saver, conn = make_checkpointer(ctx.runtime.checkpoint_db())
    try:
        graph = build_graph(rt, checkpointer=saver)
        config = {
            "configurable": {"thread_id": thread_id},
            "max_concurrency": ctx.project.max_concurrency,
            "run_name": "docagent.sync",
            "tags": ["docagent", ctx.local.provider],
            "metadata": {
                "docagent_run_id": thread_id,
                "source_branch": ctx.project.branch,
                "model_provider": ctx.local.provider,
                "model_name": ctx.local.model,
            },
        }
        try:
            result = graph.invoke(payload, config=config)
            pending = pending_interrupt(graph, config)
            if pending is not None:
                result = dict(result)
                result["__interrupt__"] = pending
            return result
        except BaseException:
            rt.release_lock()
            raise
    finally:
        conn.close()


def pending_interrupt(graph, config) -> dict | None:
    snap = graph.get_state(config)
    for task in snap.tasks:
        for intr in getattr(task, "interrupts", []) or []:
            value = intr.value if hasattr(intr, "value") else intr
            return value if isinstance(value, dict) else {"value": value}
    return None


def _run_sync(
    ctx: RunContext,
    model: StructuredModel,
    yes: bool,
    forced_scope: dict | None = None,
    run_id: str | None = None,
) -> int:
    run_id = run_id or ctx.run_id
    payload = {
        "run_id": run_id,
        "auto_approve": yes,
        "forced_scope": forced_scope or {},
    }
    try:
        result = _invoke(ctx, model, payload, run_id)
    except GraphFailure as exc:
        _die(str(exc), exc.exit_code)
    if "__interrupt__" in result:
        summary = result["__interrupt__"].get("summary", {})
        typer.echo(
            f"review required for run {run_id}:\n"
            f"  preview: {summary.get('preview_path')}\n"
            f"  changes: +{summary.get('added')} ~{summary.get('modified')} "
            f"-{summary.get('deleted')}\n"
            f"approve: docagent resume {run_id} --approve\n"
            f"reject:  docagent resume {run_id} --reject"
        )
        return EXIT_OK
    outcome = result.get("outcome", "")
    exit_code = result.get("exit_code", 0)
    if outcome == "in_sync":
        typer.echo("in sync: no changes and no pending files")
    elif outcome == "committed":
        typer.echo(f"committed vault update: {result.get('commit_sha', '')[:12]}")
    elif outcome == "no_changes":
        typer.echo("no documentation changes resulted; no commit created")
    elif outcome == "rejected":
        typer.echo("rejected; vault unchanged")
    if exit_code == EXIT_WARNINGS:
        typer.echo(
            "completed with warnings (see report); pending files remain", err=True
        )
    return exit_code


@app.command()
def init(
    repo: Path = typer.Option(..., "--repo"),
    vault: Path = typer.Option(..., "--vault"),
    branch: str = typer.Option(..., "--branch"),
    model: str = typer.Option("claude-sonnet-4-5", "--model"),
    provider: str = typer.Option("anthropic", "--provider"),
    api_key_env: str = typer.Option("", "--api-key-env"),
    init_vault: bool = typer.Option(False, "--init-vault"),
    yes: bool = typer.Option(False, "--yes"),
) -> None:
    repo = repo.resolve()
    vault = vault.resolve()
    if not repo.exists() or not gitops.is_git_repo(repo):
        _die(f"source repository is not a git repo: {repo}")
    vault.mkdir(parents=True, exist_ok=True)
    if not gitops.is_git_repo(vault):
        if not init_vault:
            _die(
                f"vault is not a git repo: {vault}; re-run with --init-vault to "
                "initialize it"
            )
        gitops.run_git(vault, "init")
        gitops.run_git(vault, "commit", "--allow-empty", "-m", "chore: init vault")
    if not gitops.run_git_ok(repo, "rev-parse", "--verify", branch):
        _die(f"branch {branch!r} does not exist in {repo}")
    project = ProjectConfig(branch=branch)
    save_project_config(vault, project)
    gitops.add_paths(vault, [".docagent/project.yaml"])
    gitops.run_git(vault, "commit", "-m", "chore: docagent project config")
    runtime_dir = runtime_dir_for(project.project_id)
    local = LocalConfig(
        repo_path=str(repo),
        vault_path=str(vault),
        provider=provider,
        model=model,
        api_key_env=api_key_env,
        runtime_dir=str(runtime_dir),
    )
    save_local_config(runtime_dir, local)
    typer.echo(
        f"initialized: vault={vault} repo={repo} branch={branch} "
        f"project_id={project.project_id}"
    )
    ctx = RunContext(
        project=project,
        local=local,
        vault=vault,
        repo=repo,
        runtime=RuntimePaths(runtime_dir),
    )
    code = _run_sync(ctx, _make_model(local), yes)
    raise typer.Exit(code)


@app.command()
def sync(
    vault: Path | None = typer.Option(None, "--vault"),
    yes: bool = typer.Option(False, "--yes"),
    max_concurrency: int | None = typer.Option(None, "--max-concurrency"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    ctx = _load_ctx(vault)
    if max_concurrency:
        ctx.project.max_concurrency = max_concurrency
    code = _run_sync(ctx, _make_model(ctx.local), yes)
    if json_out:
        report = read_report(ctx.runtime, ctx.run_id)
        typer.echo(json.dumps(report.model_dump(mode="json"), indent=2))
    raise typer.Exit(code)


@app.command()
def status(
    vault: Path | None = typer.Option(None, "--vault"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    ctx = _load_ctx(vault)
    state = load_state(ctx.vault)
    head = gitops.rev_parse(ctx.repo, ctx.project.branch)
    info: dict = {
        "branch": ctx.project.branch,
        "branch_head": head,
        "last_scanned_commit": state.last_scanned_commit,
        "last_fully_documented_commit": state.last_fully_documented_commit,
        "pending_files": state.pending_files,
        "vault_head": gitops.head_sha(ctx.vault),
    }
    try:
        changes = compute_changes(ctx.repo, ctx.project, state, head)
    except GraphFailure as exc:
        info["error"] = str(exc)
        changes = []
    info["changed_files"] = [
        {"status": c.status, "path": c.path, "old_path": c.old_path} for c in changes
    ]
    estimated_extraction_calls = 0
    for c in changes:
        if c.status == "D":
            continue
        try:
            blob = gitops.show_blob(ctx.repo, head, c.path)
            n_chunks = max(
                1,
                len(blob)
                // (ctx.project.max_chunk_tokens * ctx.project.chars_per_token),
            )
            estimated_extraction_calls += n_chunks
        except gitops.GitError:
            pass
    info["estimated_model_calls"] = {
        "extraction": estimated_extraction_calls,
        "narration": "determined after extraction",
    }
    store = ManifestStore(ctx.vault)
    manifests = store.load_all()
    index = load_symbol_index(ctx.vault)
    would_regen = []
    for pending in state.pending_files:
        manifest = manifests.get(pending)
        if manifest:
            for cls in manifest.classes:
                note = index.note_for(cls.symbol_id)
                if note:
                    would_regen.append(
                        {"note": note, "reason": f"pending file {pending}"}
                    )
    info["notes_would_regenerate"] = would_regen
    if json_out:
        typer.echo(json.dumps(info, indent=2))
    else:
        typer.echo(f"branch: {info['branch']} @ {head[:12]}")
        typer.echo(f"last scanned: {(state.last_scanned_commit or 'never')[:12]}")
        typer.echo(f"pending files: {len(state.pending_files)}")
        for p in state.pending_files:
            typer.echo(f"  pending: {p}")
        for c in info["changed_files"]:
            typer.echo(f"  change: {c['status']} {c['path']}")
        for w in would_regen:
            typer.echo(f"  would regenerate: {w['note']} ({w['reason']})")
        typer.echo(f"estimated extraction model calls: {estimated_extraction_calls}")


@app.command()
def rebuild(
    all_: bool = typer.Option(False, "--all"),
    klass: str | None = typer.Option(None, "--class"),
    section: str | None = typer.Option(None, "--section"),
    vault: Path | None = typer.Option(None, "--vault"),
    yes: bool = typer.Option(False, "--yes"),
) -> None:
    scopes = sum(bool(x) for x in (all_, klass, section))
    if scopes != 1:
        _die("exactly one of --all, --class, --section is required")
    ctx = _load_ctx(vault)
    forced = (
        {"all": True} if all_ else ({"class": klass} if klass else {"section": section})
    )
    code = _run_sync(ctx, _make_model(ctx.local), yes, forced_scope=forced)
    raise typer.Exit(code)


@app.command()
def validate(
    root: Path | None = typer.Option(None, "--root"),
    source: bool = typer.Option(False, "--source"),
    vault_check: bool = typer.Option(False, "--vault"),
) -> None:
    ctx = _load_ctx(root)
    problems: list[str] = []
    if not source and not vault_check:
        source = vault_check = True
    if source:
        state = load_state(ctx.vault)
        if state.last_scanned_commit is None:
            _die("no sync has run yet; nothing to validate")
        from .extraction.validate import validate_manifest

        store = ManifestStore(ctx.vault)
        for path, manifest in sorted(store.load_all().items()):
            try:
                blob = gitops.show_blob(ctx.repo, state.last_scanned_commit, path)
            except gitops.GitError:
                problems.append(f"{path}: blob missing at recorded commit")
                continue
            text = blob.decode("utf-8", "replace")
            anchors = scan_anchors(path, manifest.file_type, text)
            diags = validate_manifest(manifest, text, anchors, manifest.blob_sha)
            anchor_errors = [
                d
                for d in diags
                if d.rule_id != "V10" or not manifest.extraction_warnings
            ]
            for d in anchor_errors:
                if d.rule_id == "V10" and manifest.extraction_warnings:
                    continue
                problems.append(f"{path}: [{d.rule_id}] {d.message}")
    if vault_check:
        from .vault.validate import validate_staged_vault

        store = ManifestStore(ctx.vault)
        problems.extend(
            validate_staged_vault(
                ctx.vault, store.load_all(), load_symbol_index(ctx.vault)
            )
        )
    if problems:
        for p in problems[:100]:
            typer.echo(f"problem: {p}", err=True)
        raise typer.Exit(EXIT_FAILURE)
    typer.echo("validation passed")


@app.command()
def resume(
    run_id: str,
    approve: bool = typer.Option(False, "--approve"),
    reject: bool = typer.Option(False, "--reject"),
    vault: Path | None = typer.Option(None, "--vault"),
) -> None:
    if approve == reject:
        _die("exactly one of --approve or --reject is required")
    ctx = _load_ctx(vault)
    try:
        report = read_report(ctx.runtime, run_id)
    except Exception:
        _die(f"unknown run id {run_id}", EXIT_STALE)
    if report.head_commit and not gitops.run_git_ok(
        ctx.repo, "cat-file", "-e", report.head_commit
    ):
        _die(
            f"captured source commit {report.head_commit} no longer exists", EXIT_STALE
        )
    result = _invoke(
        ctx,
        _make_model(ctx.local),
        Command(resume={"approved": approve}),
        run_id,
    )
    outcome = result.get("outcome", "")
    if outcome == "rejected":
        typer.echo("rejected; vault unchanged")
        raise typer.Exit(EXIT_REJECTED)
    code = result.get("exit_code", 0)
    typer.echo(
        f"run {run_id} finished: outcome={outcome} "
        f"commit={result.get('commit_sha', '')[:12]}"
    )
    raise typer.Exit(code)


@app.command()
def spike(
    target: Path,
    repo: Path = typer.Option(..., "--repo"),
    branch: str = typer.Option(..., "--branch"),
) -> None:
    repo = repo.resolve()
    head = gitops.rev_parse(repo, branch)
    cfg = ProjectConfig(branch=branch)
    local = LocalConfig(
        repo_path=str(repo),
        vault_path="",
        provider=os.environ.get("DOCAGENT_PROVIDER", "anthropic"),
        model=os.environ.get("DOCAGENT_MODEL", "claude-sonnet-4-5"),
        api_key_env=os.environ.get("DOCAGENT_API_KEY_ENV", ""),
    )
    model = _make_model(local)
    all_paths = gitops.ls_tree(repo, head)
    prefix = "" if str(target) in (".", "") else str(target).rstrip("/") + "/"
    files = [
        p
        for p in all_paths
        if (p == str(target) or p.startswith(prefix))
        and (cfg.in_scope(p) or cfg.is_doc_hint(p))
    ]
    results = []
    total_anchors = 0
    covered_anchors = 0
    for path in files:
        result = extract_file(
            repo,
            cfg,
            model,
            FileChange(status="A", path=path),
            head,
            local.max_transient_retries,
        )
        results.append(result)
        blob = gitops.show_blob(repo, head, path)
        text = blob.decode("utf-8", "replace")
        anchors = scan_anchors(path, classify_path(path, cfg.is_doc_hint(path)), text)
        total_anchors += len(anchors.anchors)
        anchor_errors = [d for d in result.diagnostics if d.rule_id == "V10"]
        covered_anchors += len(anchors.anchors) - len(anchor_errors)
    returned_claims = sum(
        len(r.manifest.classes) + len(r.manifest.build_facts)
        for r in results
        if r.manifest
    )
    invalid_claims = sum(
        len([d for d in r.diagnostics if d.rule_id not in ("V10",)]) for r in results
    )
    accounted = len(results)
    metrics = {
        "head_commit": head,
        "files": files,
        "claim_precision": (
            (returned_claims - invalid_claims) / returned_claims
            if returned_claims
            else 1.0
        ),
        "anchor_recall": (covered_anchors / total_anchors if total_anchors else 1.0),
        "file_disposition_coverage": accounted / len(files) if files else 1.0,
        "warnings": sum(len(r.warnings) for r in results),
        "pending": [r.path for r in results if r.status in ("partial", "error")],
    }
    typer.echo(json.dumps(metrics, indent=2))
    if metrics["pending"]:
        raise typer.Exit(EXIT_WARNINGS)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
