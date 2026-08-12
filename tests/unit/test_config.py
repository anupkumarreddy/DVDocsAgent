import pytest
from pydantic import ValidationError

from docagent.config import LocalConfig, ProjectConfig


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_file_bytes", 0),
        ("max_chunk_tokens", 0),
        ("chars_per_token", 0),
        ("chunk_overlap_lines", -1),
        ("max_concurrency", 0),
        ("max_validation_retries", -1),
    ],
)
def test_project_config_rejects_invalid_limits(field: str, value: int):
    with pytest.raises(ValidationError):
        ProjectConfig(branch="main", **{field: value})


def test_local_config_rejects_unknown_provider():
    with pytest.raises(ValidationError):
        LocalConfig(repo_path="repo", vault_path="vault", provider="unknown")
