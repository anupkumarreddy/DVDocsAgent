from __future__ import annotations

import re

from pydantic import Field

from ..schemas.evidence import StrictModel

_CLASS_RE = re.compile(r"^\s*(?:virtual\s+)?class\s+(\w+)")
_DESIGN_RE = re.compile(r"^\s*(interface|module|package)\s+(\w+)")
_FUNC_RE = re.compile(r"\bfunction\b[^;]*?\b(\w+)\s*(?:\(|;|$)")
_TASK_RE = re.compile(r"\btask\b[^;]*?\b(\w+)\s*(?:\(|;|$)")
_CONFIGDB_RE = re.compile(r"uvm_config_db\s*#\s*\([^;]*?\)\s*::\s*(set|get)")
_CONNECT_RE = re.compile(r"\.connect\s*\(")
_CREATE_RE = re.compile(r"(\w+)::create\s*\(")
_PLUSARG_RE = re.compile(r"\$(value\$plusargs|test\$plusargs)\s*\(")
_MAKE_TARGET_RE = re.compile(r"^([A-Za-z0-9_.-]+)\s*:(?!=)")
_FILELIST_REF_RE = re.compile(r"(?:^|\s)-f\s+(\S+)")
_INCLUDE_RE = re.compile(r"`include\s+\"([^\"]+)\"")
_IMPORT_RE = re.compile(r"^\s*import\s+([\w:]+(?:::\*)?)")
_ENV_READ_RE = re.compile(r"\$getenv\s*\(")
_OVERRIDE_RE = re.compile(r"::set_(type|inst)_override\s*\(")
_SEQ_START_RE = re.compile(r"(\w+)\s*::\s*create\s*\([^)]*\)|(\w+)\.start\s*\(")


class Anchor(StrictModel):
    kind: str
    name: str = ""
    line: int
    text: str = ""


class AnchorSet(StrictModel):
    anchors: list[Anchor] = Field(default_factory=list)
    ambiguous: list[str] = Field(default_factory=list)

    def of_kind(self, *kinds: str) -> list[Anchor]:
        return [a for a in self.anchors if a.kind in kinds]


_SV_KINDS = {"sv", "svh"}
_BUILD_KINDS = {"makefile", "script", "regress_config", "filelist"}


def scan_anchors(path: str, file_type: str, text: str) -> AnchorSet:
    result = AnchorSet()
    if file_type == "readme_hint":
        return result
    lines = text.split("\n")
    for i, line in enumerate(lines, start=1):
        stripped = line.strip()
        if file_type in _SV_KINDS:
            m = _CLASS_RE.match(line)
            if m:
                result.anchors.append(
                    Anchor(kind="class_decl", name=m.group(1), line=i, text=stripped)
                )
            m = _DESIGN_RE.match(line)
            if m and not stripped.startswith("//"):
                result.anchors.append(
                    Anchor(
                        kind=f"{m.group(1)}_decl",
                        name=m.group(2),
                        line=i,
                        text=stripped,
                    )
                )
            for regex, kind in ((_FUNC_RE, "function_decl"), (_TASK_RE, "task_decl")):
                m = regex.search(line)
                if m and "end" + kind.split("_")[0] not in stripped:
                    result.anchors.append(
                        Anchor(kind=kind, name=m.group(1), line=i, text=stripped)
                    )
            for regex, kind in (
                (_CONFIGDB_RE, "config_db"),
                (_CONNECT_RE, "connect"),
                (_CREATE_RE, "create"),
                (_PLUSARG_RE, "plusarg"),
                (_INCLUDE_RE, "include"),
                (_IMPORT_RE, "import"),
                (_OVERRIDE_RE, "override"),
            ):
                for m in regex.finditer(line):
                    result.anchors.append(
                        Anchor(
                            kind=kind,
                            name=m.group(1) if m.groups() else "",
                            line=i,
                            text=stripped,
                        )
                    )
        elif file_type == "makefile":
            m = _MAKE_TARGET_RE.match(line)
            if m:
                result.anchors.append(
                    Anchor(kind="make_target", name=m.group(1), line=i, text=stripped)
                )
            for m in _FILELIST_REF_RE.finditer(line):
                result.anchors.append(
                    Anchor(kind="filelist_ref", name=m.group(1), line=i, text=stripped)
                )
        elif file_type in _BUILD_KINDS:
            for m in _FILELIST_REF_RE.finditer(line):
                result.anchors.append(
                    Anchor(kind="filelist_ref", name=m.group(1), line=i, text=stripped)
                )
            if file_type == "regress_config":
                m = re.match(r"^\s*-\s*name:\s*(\S+)", line)
                if m:
                    result.anchors.append(
                        Anchor(
                            kind="regression_test",
                            name=m.group(1),
                            line=i,
                            text=stripped,
                        )
                    )
            if _ENV_READ_RE.search(line):
                result.anchors.append(
                    Anchor(kind="environment_read", line=i, text=stripped)
                )
            for m in re.finditer(r"add_argument\(\s*\"(--?[\w-]+)\"", line):
                result.anchors.append(
                    Anchor(kind="plusarg", name=m.group(1), line=i, text=stripped)
                )
            for m in re.finditer(r"testPlusArgs?[\"'=:]+([\w]+)", line):
                result.anchors.append(
                    Anchor(kind="plusarg", name=m.group(1), line=i, text=stripped)
                )
    return result
