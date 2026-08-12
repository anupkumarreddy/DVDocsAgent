from __future__ import annotations

import json
import re

from docagent import gitops
from docagent.state import load_state, load_symbol_index
from tests.e2e.conftest import resume_run, run_sync
from tests.fixtures.uvn_repo import commit_change, git


def vault_files(vault):
    return {
        p.relative_to(vault).as_posix(): p.read_bytes()
        for p in vault.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }


def test_first_sync_complete_structure(e2e_env):
    env = e2e_env
    _run_id, code = run_sync(env)
    assert code == 0
    git(env.vault, "rev-parse", "HEAD")
    files = vault_files(env.vault)
    assert "00-Home.md" in files
    assert "Glossary.md" in files
    for section in (
        "Getting Started",
        "Architecture",
        "Testbench Components",
        "Configuration",
        "Testcases",
        "Build & Regression",
        "Use Cases",
    ):
        assert f"User Manual/{section}.md" in files, section
    rm_notes = [
        f for f in files if f.startswith("Reference Manual/") and f.endswith(".md")
    ]
    assert len(rm_notes) >= 10
    assert (env.vault / ".docagent/manifests/uvc/apb/apb_monitor.sv.json").exists()
    state = load_state(env.vault)
    assert state.last_scanned_commit == git(env.repo, "rev-parse", "main")
    assert state.last_fully_documented_commit is not None
    assert state.pending_files == []


def test_duplicate_class_names_get_distinct_notes(e2e_env):
    env = e2e_env
    run_sync(env)
    index = load_symbol_index(env.vault)
    base_seq_notes = [
        n for sid, n in index.notes.items() if "::class::base_seq::" in sid
    ]
    assert len(base_seq_notes) == 2
    assert len(set(base_seq_notes)) == 2
    for note in base_seq_notes:
        assert (env.vault / note).exists()


def test_every_technical_citation_resolvable(e2e_env):
    env = e2e_env
    run_sync(env)
    from docagent.state import ManifestStore

    manifests = ManifestStore(env.vault).load_all()
    spans: dict[str, list] = {}
    for m in manifests.values():
        spans.setdefault(m.file_path, [])
        for cls in m.classes:
            from docagent.narration.reference import class_evidences

            spans[m.file_path].extend(class_evidences(cls))
        spans[m.file_path].extend(f.evidence for f in m.build_facts)
    cit_re = re.compile(r"\[([\w./-]+\.(?:sv|svh|f|mk|sh|py|yaml|yml)):(\d+)\]")
    total = 0
    for rel in vault_files(env.vault):
        if not rel.endswith(".md"):
            continue
        text = (env.vault / rel).read_text()
        for m in cit_re.finditer(text):
            total += 1
            path, line = m.group(1), int(m.group(2))
            assert any(
                ev.file_path == path and ev.start_line <= line <= ev.end_line
                for ev in spans.get(path, [])
            ), f"{rel}: unresolved citation {path}:{line}"
    assert total > 0


def test_engineer_notes_survive_byte_for_byte(e2e_env):
    env = e2e_env
    run_sync(env)
    note = env.vault / "Reference Manual/apb/apb_monitor.md"
    text = note.read_text()
    human = "## Engineer Notes\n\nmy  custom   notes\nwith *emphasis* and `code`\n\n- tail\n"
    text = text.replace("## Engineer Notes\n", human)
    note.write_text(text)
    git(env.vault, "add", "-A")
    git(env.vault, "commit", "-m", "human edit")

    commit_change(
        env.repo,
        "uvc/apb/apb_monitor.sv",
        open(env.repo / "uvc/apb/apb_monitor.sv")
        .read()
        .replace("  apb_txn txn;", "  apb_txn txn;\n  bit new_field;"),
        "add field",
    )
    _run_id, code = run_sync(env)
    assert code == 0
    assert human in note.read_text()


def test_single_field_updates_only_dependent_notes(e2e_env):
    env = e2e_env
    run_sync(env)
    before = vault_files(env.vault)

    commit_change(
        env.repo,
        "uvc/apb/apb_txn.sv",
        open(env.repo / "uvc/apb/apb_txn.sv")
        .read()
        .replace(
            "  rand bit [31:0] data;", "  rand bit [31:0] data;\n  rand bit parity;"
        ),
        "add parity field",
    )
    run_sync(env)
    after = vault_files(env.vault)

    changed = {p for p in before if before.get(p) != after.get(p)}
    added = set(after) - set(before)
    assert "Reference Manual/apb/apb_txn.md" in changed | added
    allowed_prefixes = (
        "Reference Manual/apb/apb_txn.md",
        ".docagent/",
        "00-Home.md",
        "Glossary.md",
        "User Manual/Architecture.md",
        "User Manual/Testbench Components.md",
    )
    unexpected = {p for p in changed | added if not p.startswith(allowed_prefixes)}
    assert not unexpected, f"unexpectedly changed: {unexpected}"
    for _p in set(before) - changed - added:
        pass
    unchanged_note = "Reference Manual/apb/apb_driver.md"
    if unchanged_note in before and unchanged_note in after:
        assert before[unchanged_note] == after[unchanged_note]


def test_run_script_plusarg_updates_build_and_config(e2e_env):
    env = e2e_env
    run_sync(env)
    before = vault_files(env.vault)
    script = env.repo / "scripts/run_regress.py"
    commit_change(
        env.repo,
        "scripts/run_regress.py",
        script.read_text() + 'parser.add_argument("--seed", type=int)\n',
        "add seed arg",
    )
    run_sync(env)
    after = vault_files(env.vault)
    changed = {p for p in before if before.get(p) != after.get(p)}
    assert "User Manual/Build & Regression.md" in changed
    assert "User Manual/Configuration.md" in changed
    assert "User Manual/Getting Started.md" in changed


def test_deleted_class_deprecated_then_archived(e2e_env):
    env = e2e_env
    run_sync(env)
    note = env.vault / "Reference Manual/apb/apb_driver.md"
    assert note.exists()
    gitops.run_git(env.repo, "rm", "uvc/apb/apb_driver.sv")
    git(env.repo, "commit", "-m", "remove driver")
    run_sync(env)
    text = note.read_text()
    assert "deprecated: true" in text
    state = load_state(env.vault)
    assert any("apb_driver" in k for k in state.deprecation_pending)
    run_sync(env)
    assert not note.exists()
    assert (env.vault / "Reference Manual/_Removed/apb_driver.md").exists()
    state = load_state(env.vault)
    assert not any("apb_driver" in k for k in state.deprecation_pending)


def test_failed_extraction_does_not_deprecate(e2e_env):
    from docagent.extraction.prompts import ChunkExtraction
    from docagent.models import TransientModelError

    env = e2e_env
    run_sync(env)
    note = env.vault / "Reference Manual/apb/apb_monitor.md"
    note.read_text()
    m = env.repo / "uvc/apb/apb_monitor.sv"
    commit_change(env.repo, "uvc/apb/apb_monitor.sv", m.read_text() + "// touch\n")

    original = env.model.handler

    def flaky(schema, system, user):
        if schema is ChunkExtraction and "uvc/apb/apb_monitor.sv" in user:
            raise TransientModelError("boom")
        return original(schema, system, user)

    env.model.handler = flaky
    _run_id, code = run_sync(env)
    assert code == 1
    assert "deprecated: true" not in note.read_text()
    state = load_state(env.vault)
    assert "uvc/apb/apb_monitor.sv" in state.pending_files
    env.model.handler = original


def test_rename_preserves_note_identity(e2e_env):
    env = e2e_env
    run_sync(env)
    note_path = env.vault / "Reference Manual/apb/apb_monitor.md"
    note_path.read_text()
    gitops.run_git(
        env.repo, "mv", "uvc/apb/apb_monitor.sv", "uvc/apb/apb_monitor_ip.sv"
    )
    git(env.repo, "commit", "-m", "rename monitor file")
    _run_id, code = run_sync(env)
    assert code == 0
    assert note_path.exists()
    after = note_path.read_text()
    assert "apb_monitor_ip.sv" in after
    assert "apb_monitor" in after
    index = load_symbol_index(env.vault)
    new_ids = [sid for sid in index.notes if "apb_monitor_ip.sv" in sid]
    assert new_ids
    assert index.notes[new_ids[0]] == "Reference Manual/apb/apb_monitor.md"


def test_reject_review_leaves_vault_unchanged(e2e_env):
    env = e2e_env
    head_before = git(env.vault, "rev-parse", "HEAD")
    run_id, _code = run_sync(env, yes=False)
    resumed = resume_run(env, run_id, approve=False)
    assert resumed.get("outcome") == "rejected"
    assert git(env.vault, "rev-parse", "HEAD") == head_before
    assert not git(env.vault, "status", "--porcelain")


def test_interrupt_approve_produces_exactly_one_commit(e2e_env):
    env = e2e_env
    head_before = git(env.vault, "rev-parse", "HEAD")
    run_id, _code = run_sync(env, yes=False)
    resumed = resume_run(env, run_id, approve=True)
    assert resumed.get("outcome") == "committed"
    head_after = git(env.vault, "rev-parse", "HEAD")
    assert head_after != head_before
    count = git(env.vault, "rev-list", "--count", f"{head_before}..{head_after}")
    assert count == "1"


def test_crash_before_commit_resume_no_duplicate(e2e_env):
    env = e2e_env
    run_sync(env)
    head_before = git(env.vault, "rev-parse", "HEAD")
    commit_change(
        env.repo,
        "uvc/apb/apb_txn.sv",
        open(env.repo / "uvc/apb/apb_txn.sv").read() + "\n",
        "whitespace touch",
    )
    run_id, _code = run_sync(env, yes=False)
    resumed = resume_run(env, run_id, approve=True)
    assert resumed.get("outcome") == "committed"
    resume_run(env, run_id, approve=True)
    head_after = git(env.vault, "rev-parse", "HEAD")
    count = git(env.vault, "rev-list", "--count", f"{head_before}..{head_after}")
    assert count == "1"


def test_second_sync_same_sha_no_model_calls_no_commit(e2e_env):
    env = e2e_env
    run_sync(env)
    calls = env.model.stats.calls
    head = git(env.vault, "rev-parse", "HEAD")
    _run_id, code = run_sync(env)
    assert code == 0
    assert env.model.stats.calls == calls
    assert git(env.vault, "rev-parse", "HEAD") == head


def test_state_json_tracked_and_sqlite_not_in_vault(e2e_env):
    env = e2e_env
    run_sync(env)
    tracked = git(env.vault, "ls-files")
    assert ".docagent/state.json" in tracked
    assert ".docagent/project.yaml" in tracked
    assert "checkpoints.sqlite" not in tracked
    assert not git(env.vault, "status", "--porcelain")


def test_large_file_is_chunked_and_documented(e2e_env):
    env = e2e_env
    env.ctx.project.max_chunk_tokens = 200
    run_sync(env)
    from docagent.state import ManifestStore

    manifests = ManifestStore(env.vault).load_all()
    big = manifests["tb/big_generated.sv"]
    assert len(big.chunk_ranges) > 1
    assert len(big.classes) == 120
    note_count = len(
        [
            p
            for p in env.vault.rglob("Reference Manual/**/*.md")
            if "big_helper" in p.name
        ]
    )
    assert note_count == 120


def test_commit_message_format(e2e_env):
    env = e2e_env
    run_sync(env)
    msg = git(env.vault, "log", "-1", "--format=%B")
    assert re.match(
        r"docs: sync main@[0-9a-f]{12} \(\d+ RM, \d+ UM, \d+ warnings\)", msg
    )
    assert "Source-Commit:" in msg
    assert "Docagent-Run:" in msg


def test_validate_command_passes(e2e_env):
    from typer.testing import CliRunner

    from docagent.cli import app

    env = e2e_env
    run_sync(env)
    runner = CliRunner()
    result = runner.invoke(app, ["validate", "--root", str(env.vault)])
    assert result.exit_code == 0, result.output


def test_status_json(e2e_env):
    from typer.testing import CliRunner

    from docagent.cli import app

    env = e2e_env
    run_sync(env)
    runner = CliRunner()
    result = runner.invoke(app, ["status", "--vault", str(env.vault), "--json"])
    assert result.exit_code == 0, result.output
    info = json.loads(result.output)
    assert info["pending_files"] == []
    assert info["branch"] == "main"
