import pytest

from docagent.models import (
    ScriptedModel,
    TransientModelError,
    with_transient_retry,
)
from docagent.schemas.narration import UMSectionNarration


def test_transient_retry_succeeds():
    calls = {"n": 0}

    def handler(schema, system, user):
        calls["n"] += 1
        return UMSectionNarration(body="ok")

    model = ScriptedModel(handler)
    model.fail_plan = [TransientModelError("boom"), TransientModelError("boom2")]
    out = with_transient_retry(model, UMSectionNarration, "s", "u", max_retries=5)
    assert out.body == "ok"
    assert calls["n"] == 1


def test_transient_retry_exhausts():
    model = ScriptedModel(lambda s, sy, u: UMSectionNarration(body="x"))
    model.fail_plan = [TransientModelError("boom")] * 6
    with pytest.raises(TransientModelError):
        with_transient_retry(model, UMSectionNarration, "s", "u", max_retries=2)
