import pytest

from docagent.config import LocalConfig
from docagent.models import (
    LangChainStructuredModel,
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


def test_openai_provider_uses_broadly_compatible_function_calling(monkeypatch):
    seen = {}

    class Runnable:
        def invoke(self, _messages):
            return UMSectionNarration(body="ok")

    class Chat:
        def with_structured_output(self, schema, **kwargs):
            seen.update(kwargs)
            return Runnable()

    monkeypatch.setattr(
        LangChainStructuredModel,
        "_build_chat",
        staticmethod(lambda _cfg: Chat()),
    )
    cfg = LocalConfig(repo_path="/repo", vault_path="/vault", provider="openai")
    model = LangChainStructuredModel(cfg)
    assert model.invoke_structured(UMSectionNarration, "system", "user").body == "ok"
    assert seen == {"method": "function_calling"}
