from docagent.planning.dependencies import affected_rm_symbols, affected_um_sections
from docagent.schemas.delta import Delta


def test_build_change_invalidates_sections():
    deltas = [Delta(kind="build_change", file_path="Makefile")]
    sections = affected_um_sections(deltas)
    assert "Getting Started" in sections
    assert "Build & Regression" in sections


def test_config_change_invalidates_configuration():
    deltas = [Delta(kind="config_change", symbol_id="s::1")]
    sections = affected_um_sections(deltas)
    assert "Configuration" in sections


def test_config_object_field_change_targets_configuration_not_testcases():
    deltas = [
        Delta(
            kind="member_change",
            file_path="testbench/my_config.svh",
            symbol_id="testbench/my_config.svh::class::my_config::4",
            summary="my_config: changed fields",
            details={"collections": "fields", "symbol_kind": "config"},
        )
    ]
    sections = affected_um_sections(deltas)
    assert "Configuration" in sections
    assert "Testcases" not in sections
    assert "Use Cases" not in sections


def test_test_change_invalidates_testcases_and_use_cases():
    deltas = [
        Delta(
            kind="symbol_added",
            symbol_id="t.sv::class::my_test::1",
            summary="test added",
        )
    ]
    sections = affected_um_sections(deltas)
    assert "Testcases" in sections
    assert "Use Cases" in sections


def test_connectivity_change_invalidates_architecture():
    deltas = [Delta(kind="connectivity_change")]
    sections = affected_um_sections(deltas)
    assert "Architecture" in sections
    assert "Testbench Components" in sections


def test_symbol_delta_targets_rm():
    deltas = [
        Delta(
            kind="symbol_base_changed",
            symbol_id="a.sv::class::x::1",
            summary="base changed",
        )
    ]
    assert "a.sv::class::x::1" in affected_rm_symbols(deltas)
