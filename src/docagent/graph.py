from __future__ import annotations

import json
import operator
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from . import (
    GENERATOR_VERSION,
    GRAPH_VERSION,
    MANIFEST_SCHEMA_VERSION,
    PROMPT_VERSION,
    TEMPLATE_VERSION,
    gitops,
)
from .config import LocalConfig, ProjectConfig
from .extraction.extract import FileChange, FileResult, extract_file
from .models import StructuredModel
from .narration.reference import NarrationResult, RMJob, run_rm_narration
from .narration.user_manual import UMJob, run_um_narration
from .paths import allocate_note_path
from .planning import dependencies as deps_mod
from .planning.connectivity import build_connectivity, connectivity_changed
from .planning.diff import compute_deltas
from .planning.reconcile import reconcile
from .runtime import (
    RunContext,
    RunReport,
    RuntimePaths,
    VaultLock,
    remove_staging,
    write_report,
)
from .schemas.connectivity import ConnectivityGraph
from .schemas.delta import Delta
from .schemas.manifest import FileManifest
from .state import (
    DeprecationEntry,
    RunSummary,
    StateModel,
    SymbolIndex,
    dump_state,
    dump_symbol_index,
    load_state,
    load_symbol_index,
    manifest_rel_path,
)
from .vault import assemble, transaction
from .vault.links import related_links
from .vault.protected_blocks import (
    MalformedProtectedBlock,
    extract_protected_block,
    splice_protected_block,
)
from .vault.validate import validate_staged_vault


class GraphFailure(Exception):
    def __init__(self, message: str, exit_code: int = 2):
        super().__init__(message)
        self.exit_code = exit_code


class GraphState(TypedDict, total=False):
    run_id: str
    auto_approve: bool
    forced_scope: dict
    head_commit: str
    vault_head: str
    changes: list[FileChange]
    file_results: Annotated[list[FileResult], operator.add]
    prev_manifests: dict[str, FileManifest]
    manifests: dict[str, FileManifest]
    symbol_index: dict[str, str]
    deltas: list[Delta]
    connectivity: ConnectivityGraph
    rm_jobs: list[RMJob]
    um_jobs: list[UMJob]
    narration_results: Annotated[list[NarrationResult], operator.add]
    staged_paths: list[str]
    _reconcile: dict
    review: dict
    commit_sha: str
    outcome: str
    exit_code: int
    warnings: Annotated[list[str], operator.add]


class _Runtime:
    def __init__(
        self,
        ctx: RunContext,
        model: StructuredModel,
    ):
        self.ctx = ctx
        self.model = model
        self.paths: RuntimePaths = ctx.runtime
        self.lock: VaultLock | None = None
        self.report: RunReport | None = None
        self.state: StateModel | None = None
        self.trace: list[str] = []

    @property
    def vault(self) -> Path:
        return self.ctx.vault

    @property
    def repo(self) -> Path:
        return self.ctx.repo

    @property
    def cfg(self) -> ProjectConfig:
        return self.ctx.project

    @property
    def local(self) -> LocalConfig:
        return self.ctx.local

    def save_report(self) -> None:
        if self.report is not None:
            write_report(self.paths, self.report)

    def ensure_state(self, run_id: str) -> None:
        if self.lock is None:
            self.lock = VaultLock(self.paths, self.vault, run_id)
        if self.report is None:
            from .runtime import read_report

            try:
                self.report = read_report(self.paths, run_id)
            except Exception as exc:
                raise GraphFailure(
                    f"cannot resume run {run_id}: missing run report", exit_code=4
                ) from exc
        if self.state is None:
            self.state = load_state(self.vault)

    def release_lock(self) -> None:
        if self.lock is not None:
            self.lock.release()
            self.lock = None


def compute_changes(
    repo: Path, cfg: ProjectConfig, state: StateModel, head_commit: str
) -> list[FileChange]:
    if state.last_scanned_commit is None:
        paths = gitops.ls_tree(repo, head_commit)
        changes = [
            FileChange(status="A", path=p)
            for p in paths
            if cfg.in_scope(p) or cfg.is_doc_hint(p)
        ]
    else:
        if state.last_scanned_commit == head_commit:
            raw = []
        else:
            if not gitops.is_ancestor(repo, state.last_scanned_commit, head_commit):
                raise GraphFailure(
                    f"last_scanned_commit {state.last_scanned_commit} is not an "
                    f"ancestor of {head_commit} (force-push or history rewrite). "
                    "Run `docagent rebuild --all`.",
                    exit_code=2,
                )
            raw = gitops.diff_name_status(repo, state.last_scanned_commit, head_commit)
        changes = []
        for r in raw:
            in_scope = cfg.in_scope(r.path) or cfg.is_doc_hint(r.path)
            if r.status == "D":
                in_scope = cfg.in_scope(r.path) or cfg.is_doc_hint(r.path)
            if r.status in ("R", "C"):
                in_scope = (
                    in_scope or cfg.in_scope(r.old_path) or cfg.is_doc_hint(r.old_path)
                )
            if not in_scope:
                continue
            changes.append(
                FileChange(status=r.status, path=r.path, old_path=r.old_path)  # type: ignore[arg-type]
            )
    changed_paths = {c.path for c in changes}
    for pending in state.pending_files:
        if pending not in changed_paths:
            changes.append(FileChange(status="P", path=pending))
    return changes


def build_graph(rt: _Runtime, checkpointer=None):
    cfg = rt.cfg

    def load_config_and_state(state: GraphState) -> dict:
        rt.lock = VaultLock(rt.paths, rt.vault, state["run_id"])
        try:
            rt.lock.acquire()
        except Exception as exc:
            raise GraphFailure(str(exc), exit_code=4) from exc
        dirty = gitops.status_porcelain(rt.vault)
        if dirty:
            rt.release_lock()
            raise GraphFailure(
                "vault worktree is not clean; commit or stash unrelated changes "
                "before sync:\n" + "\n".join(dirty[:20]),
                exit_code=2,
            )
        rt.state = load_state(rt.vault)
        rt.paths.run_dir(state["run_id"]).mkdir(parents=True, exist_ok=True)
        rt.report = RunReport(
            run_id=state["run_id"],
            tool_version=GENERATOR_VERSION,
            graph_version=GRAPH_VERSION,
            schema_version=MANIFEST_SCHEMA_VERSION,
            prompt_version=PROMPT_VERSION,
            template_version=TEMPLATE_VERSION,
            branch=cfg.branch,
            model=rt.local.model,
            provider=rt.local.provider,
        )
        rt.save_report()
        return {}

    def capture_source_snapshot(state: GraphState) -> dict:
        assert rt.report is not None
        head = gitops.rev_parse(rt.repo, cfg.branch)
        vault_head = gitops.head_sha(rt.vault)
        rt.report.head_commit = head
        rt.report.vault_head_before = vault_head
        rt.save_report()
        return {"head_commit": head, "vault_head": vault_head}

    def discover_changes(state: GraphState) -> dict:
        assert rt.state is not None and rt.report is not None
        forced = state.get("forced_scope") or {}
        if forced.get("all"):
            paths = gitops.ls_tree(rt.repo, state["head_commit"])
            changes = [
                FileChange(status="M", path=p)
                for p in paths
                if cfg.in_scope(p) or cfg.is_doc_hint(p)
            ]
        elif forced:
            changes = []
        else:
            changes = compute_changes(rt.repo, cfg, rt.state, state["head_commit"])
        rt.report.discovered_files = [c.path for c in changes]
        rt.save_report()
        return {"changes": changes}

    def route_after_discover(state: GraphState):
        changes = state.get("changes") or []
        forced = state.get("forced_scope") or {}
        extraction = [c for c in changes]
        sends: list[Any] = [
            Send(
                "process_file",
                {
                    "change": c,
                    "head_commit": state["head_commit"],
                    "run_id": state["run_id"],
                },
            )
            for c in extraction
        ]
        if not sends:
            if forced:
                return "reconcile_manifests"
            if rt.state is not None and rt.state.deprecation_pending:
                return "reconcile_manifests"
            return "no_changes"
        return sends

    def process_file(state: dict) -> dict:
        change = state["change"]
        rt.trace.append(f"process_file:{change.path}")
        assert rt.report is not None
        result = extract_file(
            rt.repo,
            cfg,
            rt.model,
            change,
            state["head_commit"],
            max_transient_retries=rt.local.max_transient_retries,
        )
        return {"file_results": [result]}

    def no_changes(state: GraphState) -> dict:
        assert rt.report is not None
        rt.report.status = "in_sync"
        rt.report.notes.append("no changes and no pending files; vault untouched")
        rt.save_report()
        rt.release_lock()
        return {"outcome": "in_sync", "exit_code": 0}

    def reconcile_manifests(state: GraphState) -> dict:
        rt.trace.append("reconcile_manifests")
        assert rt.state is not None and rt.report is not None
        store_path = rt.vault
        from .state import ManifestStore

        prev = ManifestStore(store_path).load_all()
        results = state.get("file_results") or []
        rec = reconcile(prev, results, rt.state, state["run_id"], state["head_commit"])
        index = load_symbol_index(rt.vault)
        index_map = dict(index.notes)
        for match in rec.rename_matches:
            old_note = index_map.pop(match.old_symbol_id, None)
            if old_note:
                index_map[match.new_symbol_id] = old_note
                match.note_path = old_note
        rt.report.pending_files = rec.pending_files
        rt.report.failed_files = rec.failed_files
        rt.report.stale_files = rec.stale_files
        rt.report.deleted_files = rec.deleted_files
        rt.report.processed_files = [
            r.path for r in results if r.status in ("ok", "partial")
        ]
        rt.report.skipped_files = {
            r.path: r.skipped_reason for r in results if r.status == "skipped"
        }
        for r in results:
            for d in r.diagnostics:
                rt.report.validation_summary[d.rule_id] = (
                    rt.report.validation_summary.get(d.rule_id, 0) + 1
                )
            rt.report.model_calls += r.model_calls
        rt.save_report()
        return {
            "prev_manifests": prev,
            "manifests": rec.manifests,
            "symbol_index": index_map,
            "_reconcile": rec.model_dump(mode="json"),
        }

    def diff_manifests(state: GraphState) -> dict:
        changes = state.get("changes") or []
        rec_dump = state.get("_reconcile") or {}
        rename_carried = {
            m["old_symbol_id"]: m["new_symbol_id"]
            for m in rec_dump.get("rename_matches", [])
        }
        deltas = compute_deltas(
            state.get("prev_manifests") or {},
            state.get("manifests") or {},
            changes,
            rename_carried,
        )
        rec_newly = rec_dump.get("newly_deprecated", [])
        for entry in rec_newly:
            deltas.append(
                Delta(
                    kind="symbol_removed",
                    symbol_id=entry["symbol_id"],
                    summary="symbol removal confirmed; deprecating note",
                )
            )
        forced = state.get("forced_scope") or {}
        if forced:
            deltas.append(
                Delta(
                    kind="file_modified",
                    summary=f"forced rebuild: {json.dumps(forced)}",
                )
            )
        assert rt.report is not None
        rt.report.deltas = [d.model_dump(mode="json") for d in deltas]
        rt.save_report()
        return {"deltas": deltas}

    def build_connectivity_node(state: GraphState) -> dict:
        prev_conn = build_connectivity(state.get("prev_manifests") or {})
        cur_conn = build_connectivity(state.get("manifests") or {})
        deltas = list(state.get("deltas") or [])
        if connectivity_changed(prev_conn, cur_conn):
            deltas.append(
                Delta(
                    kind="connectivity_change",
                    summary="verified connectivity/hierarchy changed",
                )
            )
        return {"connectivity": cur_conn, "deltas": deltas}

    def plan_documents(state: GraphState) -> dict:
        assert rt.state is not None and rt.report is not None
        manifests: dict[str, FileManifest] = state.get("manifests") or {}
        deltas: list[Delta] = state.get("deltas") or []
        index_map: dict[str, str] = dict(state.get("symbol_index") or {})
        forced = state.get("forced_scope") or {}

        symbol_deltas = deps_mod.affected_rm_symbols(deltas)
        section_reasons = deps_mod.affected_um_sections(deltas)

        all_classes: dict[str, tuple[FileManifest, Any]] = {}
        for m in manifests.values():
            for cls in m.classes:
                all_classes[cls.symbol_id] = (m, cls)

        rm_jobs: list[RMJob] = []
        if forced.get("section"):
            target_ids: set[str] = set()
        elif forced.get("all"):
            target_ids = set(all_classes)
        elif forced.get("class"):
            wanted = forced["class"]
            target_ids = {
                sid
                for sid, (_, cls) in all_classes.items()
                if cls.qualified_name == wanted or cls.name == wanted or sid == wanted
            }
        else:
            target_ids = set(symbol_deltas)
        for sid in sorted(target_ids):
            if sid not in all_classes:
                continue
            m, cls = all_classes[sid]
            note_path = index_map.get(sid)
            if not note_path:
                note_path = allocate_note_path(
                    index_map,
                    assemble.desired_note_path(cls, assemble.uvc_for(m)),
                    sid,
                )
                index_map[sid] = note_path
            existing_text = ""
            existing_path = rt.vault / note_path
            if existing_path.exists():
                existing_text = existing_path.read_text(encoding="utf-8")
            try:
                enotes = extract_protected_block(existing_text) or ""
            except MalformedProtectedBlock as exc:
                raise GraphFailure(
                    f"{note_path}: {exc}; fix the protected block manually",
                    exit_code=2,
                ) from exc
            rm_jobs.append(
                RMJob(
                    symbol_id=sid,
                    note_path=note_path,
                    manifest=cls,
                    package=m.package,
                    delta_summaries=symbol_deltas.get(
                        sid, ["forced rebuild"] if forced else ["initial generation"]
                    ),
                    engineer_notes=enotes,
                    stale=m.file_path in (rt.report.stale_files if rt.report else []),
                )
            )

        um_jobs: list[UMJob] = []
        initial_sync = not (state.get("prev_manifests") or {}) and not forced.get(
            "section"
        )
        if initial_sync:
            section_reasons = {s: ["initial generation"] for s in deps_mod.UM_SECTIONS}
        if forced.get("section"):
            section_reasons = {forced["section"]: ["forced rebuild"]}
        for section in sorted(section_reasons):
            existing = rt.vault / "User Manual" / f"{section}.md"
            enotes = ""
            if existing.exists():
                try:
                    enotes = (
                        extract_protected_block(existing.read_text(encoding="utf-8"))
                        or ""
                    )
                except MalformedProtectedBlock as exc:
                    raise GraphFailure(
                        f"{existing.name}: {exc}; fix the protected block manually",
                        exit_code=2,
                    ) from exc
            um_jobs.append(
                UMJob(
                    section=section,
                    reasons=section_reasons[section],
                    manifests=list(manifests.values()),
                    engineer_notes=enotes,
                )
            )

        rt.report.regeneration_reasons = {
            **{j.note_path: j.delta_summaries for j in rm_jobs},
            **{f"User Manual/{j.section}.md": j.reasons for j in um_jobs},
        }
        rt.save_report()
        return {
            "rm_jobs": rm_jobs,
            "um_jobs": um_jobs,
            "symbol_index": index_map,
        }

    def route_to_narration(state: GraphState):
        sends: list[Any] = []
        for job in state.get("rm_jobs") or []:
            sends.append(
                Send(
                    "narrate_document",
                    {
                        "job": job,
                        "kind": "rm",
                        "run_id": state["run_id"],
                        "connectivity": state.get("connectivity")
                        or ConnectivityGraph(),
                    },
                )
            )
        for job in state.get("um_jobs") or []:
            sends.append(
                Send(
                    "narrate_document",
                    {"job": job, "kind": "um", "run_id": state["run_id"]},
                )
            )
        if not sends:
            return "assemble_staging"
        return sends

    def narrate_document(state: dict) -> dict:
        rt.trace.append(
            f"narrate_document:{state['job'].symbol_id if state['kind'] == 'rm' else state['job'].section}"
        )
        assert rt.report is not None
        job = state["job"]
        if state["kind"] == "rm":
            result = run_rm_narration(
                rt.model,
                job,
                state.get("connectivity") or ConnectivityGraph(),
                rt.local.max_transient_retries,
            )
        else:
            result = run_um_narration(rt.model, job, rt.local.max_transient_retries)
        rt.report.model_calls += result.model_calls
        rt.save_report()
        out: dict = {"narration_results": [result]}
        if result.warnings:
            out["warnings"] = result.warnings
        return out

    def assemble_staging(state: GraphState) -> dict:
        rt.trace.append("assemble_staging")
        assert rt.state is not None and rt.report is not None
        staging = rt.paths.staging_dir(state["run_id"])
        transaction.stage_from_head(rt.vault, staging)
        manifests: dict[str, FileManifest] = state.get("manifests") or {}
        prev: dict[str, FileManifest] = state.get("prev_manifests") or {}
        index = SymbolIndex(notes=dict(state.get("symbol_index") or {}))
        deltas: list[Delta] = state.get("deltas") or []
        results = state.get("file_results") or []
        narration = {r.job_key: r for r in (state.get("narration_results") or [])}
        staged: set[str] = set()

        written = {r.path for r in results if r.manifest is not None}
        deleted = {r.path for r in results if r.status == "deleted"}
        renamed_old = {r.old_path for r in results if r.old_path and r.status == "R"}
        for path, manifest in sorted(manifests.items()):
            if path in written or (path in prev and prev[path] != manifest):
                rel = manifest_rel_path(path)
                from .state import ManifestStore

                content = ManifestStore(rt.vault).dump(manifest)
                transaction.write_staged(staging, rel, content.encode())
                staged.add(rel)
        for path in deleted | renamed_old:
            rel = manifest_rel_path(path)
            transaction.delete_staged(staging, rel)
            staged.add(rel)

        names: dict[str, str] = {}
        for m in manifests.values():
            for cls in m.classes:
                names[cls.symbol_id] = cls.name

        rec_dump = state.get("_reconcile") or {}
        for entry in rec_dump.get("newly_deprecated", []):
            sid = entry["symbol_id"]
            note = index.notes.get(sid)
            if not note:
                continue
            vault_note = rt.vault / note
            if not vault_note.exists():
                continue
            text = vault_note.read_text(encoding="utf-8")
            updated = text.replace("deprecated: false", "deprecated: true", 1)
            warning = (
                f"> [!warning] Removed in source commit "
                f"`{state['head_commit'][:12]}`; pending archive.\n"
            )
            if "\n\n" in updated:
                head_part, rest = updated.split("\n\n", 1)
                updated = head_part + "\n\n" + warning + rest
            transaction.write_staged(staging, note, updated.encode())
            staged.add(note)
        for entry in rec_dump.get("archive_ready", []):
            sid = entry["symbol_id"]
            note = index.notes.get(sid)
            if not note:
                continue
            if cfg.deprecation_policy == "archive":
                target = "Reference Manual/_Removed/" + note.rsplit("/", 1)[-1]
                source_text = (rt.vault / note).read_text(encoding="utf-8")
                transaction.write_staged(staging, target, source_text.encode())
                transaction.delete_staged(staging, note)
                staged.add(target)
                staged.add(note)
                index.notes.pop(sid, None)
            else:
                transaction.delete_staged(staging, note)
                staged.add(note)
                index.notes.pop(sid, None)
        rm_jobs_by_symbol = {j.symbol_id: j for j in (state.get("rm_jobs") or [])}
        for sid, job in sorted(rm_jobs_by_symbol.items()):
            result = narration.get(sid)
            if result is None:
                continue
            related = related_links(result.symbol_refs, names, index)
            warnings = list(result.warnings)
            if not result.ok:
                warnings.append("narration required cleanup of unsupported content")
            content = assemble.render_rm_note(
                job,
                job.manifest,
                result,
                state["head_commit"],
                assemble.uvc_for(manifests[job.manifest.declaration.file_path]),
                related,
                warnings,
            )
            content = splice_protected_block(content, job.engineer_notes or None)
            transaction.write_staged(staging, job.note_path, content.encode())
            staged.add(job.note_path)

        for job in state.get("um_jobs") or []:
            result = narration.get(job.section)
            if result is None:
                continue
            related = related_links(result.symbol_refs, names, index)
            content = assemble.render_um_note(
                job.section, result, state["head_commit"], related
            )
            content = splice_protected_block(content, job.engineer_notes or None)
            rel = f"User Manual/{job.section}.md"
            transaction.write_staged(staging, rel, content.encode())
            staged.add(rel)

        if deltas:
            glossary = assemble.render_glossary(index, manifests)
            glossary = splice_protected_block(
                glossary,
                extract_protected_block(
                    (rt.vault / "Glossary.md").read_text(encoding="utf-8")
                )
                if (rt.vault / "Glossary.md").exists()
                else None,
            )
            transaction.write_staged(staging, "Glossary.md", glossary.encode())
            staged.add("Glossary.md")
            deprecated_names = [
                e["symbol_id"] for e in rec_dump.get("newly_deprecated", [])
            ]
            home = assemble.render_home(
                cfg.branch,
                state["head_commit"],
                len(index.notes),
                deps_mod.UM_SECTIONS,
                rt.report.pending_files if rt.report else [],
                deprecated_names,
            )
            transaction.write_staged(staging, "00-Home.md", home.encode())
            staged.add("00-Home.md")

        transaction.write_staged(
            staging, ".docagent/symbol_index.json", dump_symbol_index(index).encode()
        )
        staged.add(".docagent/symbol_index.json")

        deps_index = deps_mod.load_deps_index(rt.vault)
        for job in state.get("rm_jobs") or []:
            result = narration.get(job.symbol_id)
            if result:
                deps_index.notes[job.note_path] = deps_mod.NoteDeps(
                    sources=[job.manifest.declaration.file_path],
                    symbols=result.symbol_refs,
                    reasons=job.delta_summaries,
                )
        for job in state.get("um_jobs") or []:
            result = narration.get(job.section)
            if result:
                deps_index.notes[f"User Manual/{job.section}.md"] = deps_mod.NoteDeps(
                    sources=[m.file_path for m in job.manifests],
                    symbols=result.symbol_refs,
                    reasons=job.reasons,
                )
        transaction.write_staged(
            staging,
            ".docagent/deps.json",
            deps_mod.dump_deps_index(deps_index).encode(),
        )
        staged.add(".docagent/deps.json")

        rt.report.staged_paths = sorted(staged)
        rt.save_report()
        return {"staged_paths": sorted(staged)}

    def validate_staging(state: GraphState) -> dict:
        staging = rt.paths.staging_dir(state["run_id"])
        index = SymbolIndex(notes=dict(state.get("symbol_index") or {}))
        problems = validate_staged_vault(staging, state.get("manifests") or {}, index)
        if problems:
            raise GraphFailure(
                "staged vault validation failed:\n" + "\n".join(problems[:50]),
                exit_code=2,
            )
        return {}

    def prepare_preview(state: GraphState) -> dict:
        assert rt.state is not None and rt.report is not None
        staging = rt.paths.staging_dir(state["run_id"])
        preview = transaction.compute_preview(rt.vault, staging)
        preview_path = rt.paths.preview_path(state["run_id"])
        preview_path.write_text(preview.unified_diff, encoding="utf-8")

        new_state = rt.state.model_copy(deep=True)
        new_state.last_attempted_commit = state["head_commit"]
        new_state.last_scanned_commit = state["head_commit"]
        new_state.pending_files = sorted(rt.report.pending_files)
        if not rt.report.pending_files:
            new_state.last_fully_documented_commit = state["head_commit"]
        for entry_dump in (state.get("_reconcile") or {}).get("newly_deprecated", []):
            sid = entry_dump["symbol_id"]
            if sid not in new_state.deprecation_pending:
                index_map = state.get("symbol_index") or {}
                new_state.deprecation_pending[sid] = DeprecationEntry(
                    symbol_id=sid,
                    note_path=index_map.get(sid, ""),
                    removed_commit=state["head_commit"],
                    first_missing_run_id=state["run_id"],
                )
        for sid in (state.get("_reconcile") or {}).get("deprecation_resurrected", []):
            new_state.deprecation_pending.pop(sid, None)
        for entry in (state.get("_reconcile") or {}).get("archive_ready", []):
            new_state.deprecation_pending.pop(entry["symbol_id"], None)
        new_state.record_run(
            RunSummary(
                run_id=state["run_id"],
                head_commit=state["head_commit"],
                status="pending_review",
                warnings=len(rt.report.warnings) + len(state.get("warnings") or []),
            )
        )
        new_state.last_run_id = state["run_id"]
        transaction.write_staged(
            staging, ".docagent/state.json", dump_state(new_state).encode()
        )
        preview2 = transaction.compute_preview(rt.vault, staging)
        preview_path.write_text(preview2.unified_diff, encoding="utf-8")
        rt.save_report()
        return {
            "staged_paths": sorted(
                set(preview2.added) | set(preview2.modified) | set(preview2.deleted)
            ),
            "review": {
                "summary": {
                    "added": len(preview2.added),
                    "modified": len(preview2.modified),
                    "deleted": len(preview2.deleted),
                    "preview_path": str(preview_path),
                    "run_id": state["run_id"],
                }
            },
        }

    def review_gate(state: GraphState) -> dict:
        rt.trace.append("review_gate")
        if state.get("auto_approve"):
            return {"review": {**state["review"], "approved": True, "auto": True}}
        decision = interrupt(
            {
                "kind": "review",
                "run_id": state["run_id"],
                "summary": state["review"]["summary"],
                "message": "Review preview.patch, then run "
                f"`docagent resume {state['run_id']} --approve|--reject`",
            }
        )
        approved = (
            bool(isinstance(decision, dict) and decision.get("approved"))
            or decision is True
        )
        return {"review": {**state["review"], "approved": approved}}

    def route_after_review(state: GraphState):
        if (state.get("review") or {}).get("approved"):
            return "promote_and_commit"
        return "abort_cleanup"

    def abort_cleanup(state: GraphState) -> dict:
        rt.ensure_state(state["run_id"])
        assert rt.report is not None
        remove_staging(rt.paths, state["run_id"])
        rt.report.status = "rejected"
        rt.save_report()
        rt.release_lock()
        return {"outcome": "rejected", "exit_code": 3}

    def promote_and_commit(state: GraphState) -> dict:
        rt.trace.append("promote_and_commit")
        rt.ensure_state(state["run_id"])
        assert rt.report is not None
        run_id = state["run_id"]
        if transaction.run_already_committed(rt.vault, run_id, state["head_commit"]):
            rt.report.commit_sha = gitops.head_sha(rt.vault)
            rt.save_report()
            return {"commit_sha": rt.report.commit_sha, "outcome": "committed"}
        if gitops.head_sha(rt.vault) != state["vault_head"]:
            raise GraphFailure(
                "vault HEAD changed during run; aborting instead of merging. "
                "Re-run sync.",
                exit_code=4,
            )
        staging = rt.paths.staging_dir(run_id)
        paths = state.get("staged_paths") or []
        n_rm = len(state.get("rm_jobs") or [])
        n_um = len(state.get("um_jobs") or [])
        n_warn = len(rt.report.warnings) + len(state.get("warnings") or [])
        message = (
            f"docs: sync {cfg.branch}@{state['head_commit'][:12]} "
            f"({n_rm} RM, {n_um} UM, {n_warn} warnings)\n\n"
            f"Docagent-Run: {run_id}\n"
            f"Source-Commit: {state['head_commit']}\n"
        )
        transaction.promote(rt.vault, staging, paths)
        try:
            commit_sha = transaction.commit_allowlist(rt.vault, paths, message)
        except Exception:
            transaction.restore_vault_paths(rt.vault, paths)
            raise
        if commit_sha is None:
            rt.report.notes.append(
                "tracked diff empty after staging; no commit created"
            )
            remove_staging(rt.paths, run_id)
            rt.save_report()
            return {"commit_sha": "", "outcome": "no_changes"}
        rt.report.commit_sha = commit_sha
        rt.report.vault_head_after = commit_sha
        rt.report.committed_paths = paths
        remove_staging(rt.paths, run_id)
        rt.save_report()
        return {"commit_sha": commit_sha, "outcome": "committed"}

    def finalize_state(state: GraphState) -> dict:
        rt.ensure_state(state["run_id"])
        assert rt.report is not None
        exit_code = 0
        if rt.report.pending_files:
            exit_code = 1
        if state.get("warnings"):
            exit_code = max(exit_code, 1)
        current_branch_head = gitops.rev_parse(rt.repo, cfg.branch)
        if current_branch_head != state["head_commit"]:
            rt.report.notes.append(
                f"branch advanced during run to {current_branch_head[:12]}; "
                "run sync again"
            )
        rt.report.status = (
            "committed" if state.get("commit_sha") else state.get("outcome", "done")
        )
        rt.save_report()
        rt.release_lock()
        return {"exit_code": exit_code}

    builder = StateGraph(GraphState)
    builder.add_node("load_config_and_state", load_config_and_state)
    builder.add_node("capture_source_snapshot", capture_source_snapshot)
    builder.add_node("discover_changes", discover_changes)
    builder.add_node("process_file", process_file)
    builder.add_node("no_changes", no_changes)
    builder.add_node("reconcile_manifests", reconcile_manifests)
    builder.add_node("diff_manifests", diff_manifests)
    builder.add_node("build_connectivity", build_connectivity_node)
    builder.add_node("plan_documents", plan_documents)
    builder.add_node("narrate_document", narrate_document)
    builder.add_node("assemble_staging", assemble_staging)
    builder.add_node("validate_staging", validate_staging)
    builder.add_node("prepare_preview", prepare_preview)
    builder.add_node("review_gate", review_gate)
    builder.add_node("abort_cleanup", abort_cleanup)
    builder.add_node("promote_and_commit", promote_and_commit)
    builder.add_node("finalize_state", finalize_state)

    builder.add_edge(START, "load_config_and_state")
    builder.add_edge("load_config_and_state", "capture_source_snapshot")
    builder.add_edge("capture_source_snapshot", "discover_changes")
    builder.add_conditional_edges(
        "discover_changes",
        route_after_discover,
        ["process_file", "reconcile_manifests", "no_changes"],
    )
    builder.add_edge("process_file", "reconcile_manifests")
    builder.add_edge("reconcile_manifests", "diff_manifests")
    builder.add_edge("diff_manifests", "build_connectivity")
    builder.add_edge("build_connectivity", "plan_documents")
    builder.add_conditional_edges(
        "plan_documents",
        route_to_narration,
        ["narrate_document", "assemble_staging"],
    )
    builder.add_edge("narrate_document", "assemble_staging")
    builder.add_edge("assemble_staging", "validate_staging")
    builder.add_edge("validate_staging", "prepare_preview")
    builder.add_edge("prepare_preview", "review_gate")
    builder.add_conditional_edges(
        "review_gate",
        route_after_review,
        ["promote_and_commit", "abort_cleanup"],
    )
    builder.add_edge("promote_and_commit", "finalize_state")
    builder.add_edge("abort_cleanup", END)
    builder.add_edge("finalize_state", END)
    builder.add_edge("no_changes", END)

    return builder.compile(checkpointer=checkpointer)


def make_checkpointer(db_path: Path):
    import sqlite3

    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langgraph.checkpoint.sqlite import SqliteSaver

    allowed_types = [
        FileChange,
        FileResult,
        FileManifest,
        Delta,
        ConnectivityGraph,
        RMJob,
        UMJob,
        NarrationResult,
    ]

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    saver = SqliteSaver(
        conn,
        serde=JsonPlusSerializer(allowed_msgpack_modules=allowed_types),
    )
    saver.setup()
    return saver, conn
