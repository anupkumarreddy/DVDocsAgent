from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from .config import LocalConfig

T = TypeVar("T", bound=BaseModel)


class TransientModelError(Exception):
    retry_after: float | None

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class PermanentModelError(Exception):
    pass


class StructuredModel(Protocol):
    def invoke_structured(self, schema: type[T], system: str, user: str) -> T: ...


class ModelStats:
    def __init__(self) -> None:
        self.calls = 0
        self.transient_retries = 0


class LangChainStructuredModel:
    def __init__(self, cfg: LocalConfig, stats: ModelStats | None = None):
        self.cfg = cfg
        self.stats = stats or ModelStats()
        self._chain_cache: dict[type[BaseModel], Any] = {}
        self._chat = self._build_chat(cfg)

    @staticmethod
    def _build_chat(cfg: LocalConfig):  # lazy provider imports; no key needed at import
        import os

        kwargs: dict = {"model": cfg.model, "temperature": cfg.temperature}
        if cfg.base_url:
            kwargs["base_url"] = cfg.base_url
        if cfg.api_key_env:
            key = os.environ.get(cfg.api_key_env, "")
            if not key:
                raise PermanentModelError(
                    f"API key environment variable {cfg.api_key_env} is not set"
                )
            kwargs["api_key"] = key
        if cfg.provider == "anthropic":
            from langchain_anthropic import ChatAnthropic

            return ChatAnthropic(**kwargs)
        if cfg.provider == "openai":
            from langchain_openai import ChatOpenAI

            return ChatOpenAI(**kwargs)
        raise PermanentModelError(f"unsupported provider: {cfg.provider!r}")

    def invoke_structured(self, schema: type[T], system: str, user: str) -> T:
        chain = self._chain_cache.get(schema)
        if chain is None:
            kwargs = (
                {"method": "function_calling"} if self.cfg.provider == "openai" else {}
            )
            chain = self._chat.with_structured_output(schema, **kwargs)
            self._chain_cache[schema] = chain
        messages = [("system", system), ("human", user)]
        self.stats.calls += 1
        try:
            result = chain.invoke(messages)
            if isinstance(result, schema):
                return result
            return schema.model_validate(result)
        except Exception as exc:
            if _is_transient(exc) or isinstance(exc, ValidationError):
                self.stats.transient_retries += 1
                raise TransientModelError(
                    str(exc), retry_after=getattr(exc, "retry_after", None)
                ) from exc
            raise PermanentModelError(str(exc)) from exc


def _is_transient(exc: Exception) -> bool:
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (408, 409, 425, 429, 500, 502, 503, 504):
        return True
    name = type(exc).__name__.lower()
    return any(
        k in name
        for k in ("timeout", "connection", "ratelimit", "server", "unavailable")
    )


class ScriptedModel:
    def __init__(
        self,
        handler: Callable[[type, str, str], BaseModel],
        stats: ModelStats | None = None,
    ):
        self.handler = handler
        self.stats = stats or ModelStats()
        self.fail_plan: list[Exception] = []

    def invoke_structured(self, schema: type[T], system: str, user: str) -> T:
        self.stats.calls += 1
        if self.fail_plan:
            exc = self.fail_plan.pop(0)
            if isinstance(exc, TransientModelError):
                self.stats.transient_retries += 1
            raise exc
        result = self.handler(schema, system, user)
        if isinstance(result, schema):
            return result
        return schema.model_validate(result)


def with_transient_retry(
    model: StructuredModel,
    schema: type[T],
    system: str,
    user: str,
    max_retries: int = 5,
) -> T:
    delay = 0.5
    last: Exception | None = None
    for attempt in range(1 + max_retries):
        try:
            return model.invoke_structured(schema, system, user)
        except TransientModelError as exc:
            last = exc
            if attempt == max_retries:
                break
            time.sleep(exc.retry_after if exc.retry_after else delay)
            delay = min(delay * 2, 30.0)
    assert last is not None
    raise last
