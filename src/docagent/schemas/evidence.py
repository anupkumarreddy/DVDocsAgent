from __future__ import annotations

import hashlib

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(StrictModel):
    file_path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    quote: str


class SymbolRef(StrictModel):
    symbol_id: str
    display_name: str


def make_symbol_id(file_path: str, kind: str, name: str, declaration_line: int) -> str:
    return f"{file_path}::{kind}::{name}::{declaration_line}"


def short_hash(text: str, n: int = 8) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:n]
