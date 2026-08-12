from __future__ import annotations

from pathlib import PurePosixPath

FileType = str


def classify_path(path: str, is_doc_hint: bool = False) -> FileType:
    name = PurePosixPath(path).name
    lower = name.lower()
    suffix = PurePosixPath(path).suffix.lower()
    if is_doc_hint:
        return "readme_hint"
    if suffix == ".sv":
        return "sv"
    if suffix == ".svh":
        return "svh"
    if suffix == ".f":
        return "filelist"
    if name == "Makefile" or suffix == ".mk":
        return "makefile"
    if suffix in (".yaml", ".yml"):
        return "regress_config"
    if suffix == ".sh":
        return "script"
    if suffix == ".py":
        if "regress" in lower:
            return "regress_config"
        return "script"
    return "other_text"
