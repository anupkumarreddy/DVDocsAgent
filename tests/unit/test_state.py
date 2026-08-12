import json

from docagent.state import (
    MAX_RECENT_RUNS,
    RunSummary,
    StateModel,
    dump_state,
    load_state,
)


def test_default_state(tmp_path):
    state = load_state(tmp_path)
    assert state.schema_version == 1
    assert state.last_scanned_commit is None
    assert state.pending_files == []


def test_roundtrip(tmp_path):
    state = StateModel(last_scanned_commit="abc", pending_files=["a.sv"])
    (tmp_path / ".docagent").mkdir()
    (tmp_path / ".docagent" / "state.json").write_text(dump_state(state))
    loaded = load_state(tmp_path)
    assert loaded.last_scanned_commit == "abc"
    assert loaded.pending_files == ["a.sv"]


def test_migration_placeholder(tmp_path):
    (tmp_path / ".docagent").mkdir()
    data = {"schema_version": 0, "last_scanned_commit": "x"}
    (tmp_path / ".docagent" / "state.json").write_text(json.dumps(data))
    loaded = load_state(tmp_path)
    assert loaded.schema_version == 1
    assert loaded.last_scanned_commit == "x"


def test_newer_version_rejected(tmp_path):
    (tmp_path / ".docagent").mkdir()
    (tmp_path / ".docagent" / "state.json").write_text(
        json.dumps({"schema_version": 99})
    )
    try:
        load_state(tmp_path)
        raise AssertionError()
    except ValueError:
        pass


def test_recent_runs_bounded():
    state = StateModel()
    for i in range(MAX_RECENT_RUNS + 5):
        state.record_run(RunSummary(run_id=f"r{i}", head_commit="h", status="ok"))
    assert len(state.recent_runs) == MAX_RECENT_RUNS
    assert state.last_run_id == f"r{MAX_RECENT_RUNS + 4}"
