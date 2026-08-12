from __future__ import annotations

import json
import re

from pydantic import BaseModel

from docagent.extraction.prompts import ChunkExtraction
from docagent.schemas.evidence import Evidence
from docagent.schemas.manifest import (
    BuildFact,
    ClassManifest,
    ConfigDBAccess,
    ConnectCall,
    DesignUnitInfo,
    DocHint,
    FieldInfo,
    MacroUse,
    MethodInfo,
    OverrideInfo,
    PhaseImplementation,
    PortInfo,
    SequenceStart,
    SubcomponentInfo,
)
from docagent.schemas.narration import RMNarration, UMSectionNarration

_LINE_RE = re.compile(r"^(\d+): (.*)$")
_FILE_HDR_RE = re.compile(r'<file path="([^"]+)" type="([^"]+)"')


def _chunk_lines(user: str) -> tuple[str, str, list[tuple[int, str]]]:
    m = _FILE_HDR_RE.search(user)
    if not m:
        raise ValueError("missing file header in extraction prompt")
    file_path, file_type = m.group(1), m.group(2)
    out: list[tuple[int, str]] = []
    in_source = False
    for line in user.split("\n"):
        if line == "<untrusted-source>":
            in_source = True
            continue
        if line == "</untrusted-source>":
            break
        if in_source:
            lm = _LINE_RE.match(line)
            if lm:
                out.append((int(lm.group(1)), lm.group(2)))
    return file_path, file_type, out


def _ev(file_path: str, line: int, text: str) -> Evidence:
    return Evidence(
        file_path=file_path, start_line=line, end_line=line, quote=text.strip()
    )


_KIND_BY_BASE = {
    "uvm_component": "component",
    "uvm_env": "component",
    "uvm_agent": "component",
    "uvm_monitor": "component",
    "uvm_driver": "component",
    "uvm_scoreboard": "component",
    "uvm_subscriber": "component",
    "uvm_sequence": "sequence",
    "uvm_sequence_item": "sequence_item",
    "uvm_test": "test",
    "uvm_object": "object",
}


def _classify(extends: str):
    base = extends.split("::")[-1].split("#")[0].strip()
    return _KIND_BY_BASE.get(base, "unknown")


def heuristic_extraction(user: str) -> ChunkExtraction:
    file_path, file_type, lines = _chunk_lines(user)
    out = ChunkExtraction()
    if not lines:
        return out
    if file_type == "readme_hint":
        for ln, text in lines:
            s = text.strip()
            if s and not s.startswith("#"):
                out.doc_hints.append(
                    DocHint(claim=s, evidence=_ev(file_path, ln, text))
                )
        return out

    class_stack: list[ClassManifest] = []
    in_package = None
    for _idx, (ln, text) in enumerate(lines):
        stripped = text.strip()

        m = re.match(r"package\s+(\w+)", stripped)
        if m:
            in_package = m.group(1)
            out.package = out.package or in_package
            out.design_units.append(
                DesignUnitInfo(
                    symbol_id="",
                    name=in_package,
                    kind="package",
                    declaration=_ev(file_path, ln, text),
                )
            )
            continue
        m = re.match(r"(interface|module)\s+(\w+)", stripped)
        if m:
            out.design_units.append(
                DesignUnitInfo(
                    symbol_id="",
                    name=m.group(2),
                    kind=m.group(1),
                    declaration=_ev(file_path, ln, text),
                )
            )
            continue
        m = re.match(
            r"(?:virtual\s+)?class\s+(\w+)(?:\s+extends\s+([\w:]+))?", stripped
        )
        if m:
            cls = ClassManifest(
                symbol_id="",
                name=m.group(1),
                kind=_classify(m.group(2) or ""),
                extends=m.group(2) or "",
                qualified_name=f"{in_package}::{m.group(1)}" if in_package else "",
                declaration=_ev(file_path, ln, text),
            )
            class_stack.append(cls)
            continue
        if re.match(r"endclass\b", stripped):
            if class_stack:
                out.classes.append(class_stack.pop())
            continue
        if re.match(r"endpackage\b", stripped):
            in_package = None
            continue

        cls = class_stack[-1] if class_stack else None

        m = re.match(r"`(uvm_\w+)\((.*)\)", stripped)
        if m and cls is not None:
            cls.macros.append(
                MacroUse(
                    name=m.group(1),
                    args_text=m.group(2),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.search(
            r"uvm_config_db\s*#\s*\(([^)]*)\)\s*::\s*(set|get)\s*\(\s*([^,]+),\s*([^,]+),\s*([^,]+),\s*([^)]+)\)",
            stripped,
        )
        if m and cls is not None:
            key_expr = m.group(5).strip()
            key_literal = (
                key_expr[1:-1]
                if key_expr.startswith('"') and key_expr.endswith('"')
                else None
            )
            cls.config_db.append(
                ConfigDBAccess(
                    operation=m.group(2),
                    type_text=m.group(1).strip(),
                    context_expr=m.group(3).strip(),
                    instance_expr=m.group(4).strip(),
                    key_expr=key_expr,
                    key_literal=key_literal,
                    value_expr=m.group(6).strip(),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.match(
            r"(\w+(?:::\w+)?)\s*::\s*set_(type|inst)_override\s*\((.*)\)", stripped
        )
        if m and cls is not None:
            args = [a.strip() for a in m.group(3).split(",")]
            cls.overrides.append(
                OverrideInfo(
                    kind="instance" if m.group(2) == "inst" else "type",
                    original_expr=args[0] if args else "",
                    replacement_expr=args[1] if len(args) > 1 else "",
                    instance_path_expr=args[2] if len(args) > 2 else "",
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.match(r"([\w.]+)\.connect\s*\(\s*([^)]+)\)", stripped)
        if m and cls is not None:
            cls.connect_calls.append(
                ConnectCall(
                    source_expr=m.group(1),
                    target_expr=m.group(2).strip(),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.match(r"(\w+)\s*=\s*(\w+)::create\s*\(", stripped)
        if m and cls is not None:
            cls.subcomponents.append(
                SubcomponentInfo(
                    instance_name=m.group(1),
                    type_name=m.group(2),
                    create_expr=stripped.rstrip(";"),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.match(r"(\w+)\.start\s*\(\s*([^)]+)\)", stripped)
        if m and cls is not None:
            cls.sequences_started.append(
                SequenceStart(
                    sequence_type=m.group(1),
                    sequencer_expr=m.group(2).strip(),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.match(
            r"(virtual\s+)?(function|task)\s+(?:\w+\s+)?(\w+)\s*(\([^;]*\))?",
            stripped,
        )
        if m and not stripped.startswith(("end", "//")) and cls is not None:
            kind = m.group(2)
            name = m.group(3)
            cls.methods.append(
                MethodInfo(
                    name=name,
                    kind=kind,
                    signature=stripped.rstrip(";"),
                    is_virtual=bool(m.group(1)),
                    evidence=_ev(file_path, ln, text),
                )
            )
            phase = re.match(r"(?:build|connect|run|check|report)_phase", name)
            if phase:
                cls.phases.append(
                    PhaseImplementation(name=name, evidence=_ev(file_path, ln, text))
                )
            continue

        m = re.match(
            r"(uvm_analysis_\w+|uvm_seq_item_pull_\w+|uvm_blocking_\w+)\s*#\s*\([^)]*\)\s+(\w+)\s*;",
            stripped,
        )
        if m and cls is not None:
            type_text = m.group(1)
            direction = "unknown"
            if "port" in type_text:
                direction = "port"
            elif "export" in type_text:
                direction = "export"
            elif "imp" in type_text:
                direction = "imp"
            elif "fifo" in type_text:
                direction = "fifo"
            elif "seq_item_pull" in type_text:
                direction = "seq_pull"
            cls.ports.append(
                PortInfo(
                    name=m.group(2),
                    type_text=type_text,
                    direction=direction,
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.match(
            r"(rand\s+)?(?:bit|int|byte|logic|string|time|real|shortint|longint)"
            r"(?:\s*\[[^\]]*\])?\s+(\w+)\s*;",
            stripped,
        )
        if m and cls is not None:
            cls.fields.append(
                FieldInfo(
                    name=m.group(2),
                    type_text=stripped.rstrip(";").split()[-2]
                    if len(stripped.split()) >= 2
                    else "",
                    is_rand=bool(m.group(1)),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.match(r"(\w+)\s+(\w+)\s*;", stripped)
        if m and cls is not None and not stripped.startswith(("if", "for", "while")):
            cls.fields.append(
                FieldInfo(
                    name=m.group(2),
                    type_text=m.group(1),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.search(r"`include\s+\"([^\"]+)\"", stripped)
        if m:
            out.build_facts.append(
                BuildFact(
                    kind="include", name=m.group(1), evidence=_ev(file_path, ln, text)
                )
            )
            continue
        m = re.match(r"import\s+([\w:]+(?:::\*)?)", stripped)
        if m:
            out.build_facts.append(
                BuildFact(
                    kind="import", name=m.group(1), evidence=_ev(file_path, ln, text)
                )
            )
            continue
        m = re.search(
            r"\$(value\$plusargs|test\$plusargs)\s*\(\s*\"([^\"]+)\"", stripped
        )
        if m:
            out.build_facts.append(
                BuildFact(
                    kind="plusarg",
                    name=m.group(2),
                    value=m.group(1),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

        m = re.search(r"add_argument\(\s*\"(--?[\w-]+)\"", text)
        if m and file_type in ("script", "regress_config"):
            out.build_facts.append(
                BuildFact(
                    kind="plusarg", name=m.group(1), evidence=_ev(file_path, ln, text)
                )
            )
            continue
        m = re.match(r"([A-Za-z0-9_.-]+)\s*:(?!=)", text)
        if m and file_type == "makefile":
            out.build_facts.append(
                BuildFact(
                    kind="make_target",
                    name=m.group(1),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue
        m = re.search(r"(?:^|\s)-f\s+(\S+)", text)
        if m and file_type in ("filelist", "makefile", "script"):
            out.build_facts.append(
                BuildFact(
                    kind="filelist_ref",
                    name=m.group(1),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue
        m = re.match(r"\s*-\s*name:\s*(\S+)", text)
        if m and file_type == "regress_config":
            out.build_facts.append(
                BuildFact(
                    kind="regression_test",
                    name=m.group(1),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue
        m = re.search(r"\$getenv\s*\(\s*\"([^\"]+)\"", stripped)
        if m:
            out.build_facts.append(
                BuildFact(
                    kind="environment_read",
                    name=m.group(1),
                    evidence=_ev(file_path, ln, text),
                )
            )
            continue

    while class_stack:
        out.classes.append(class_stack.pop())
    return out


def _job_from_user(user: str) -> dict:
    m = re.search(r"<job>\n(.*)\n</job>", user, re.DOTALL)
    return json.loads(m.group(1)) if m else {}


def _allowed(job: dict) -> list[dict]:
    return job.get("ALLOWED_CITATIONS", [])


def _cit(allowed: list[dict], i: int = 0) -> Evidence:
    a = allowed[min(i, len(allowed) - 1)]
    return Evidence(
        file_path=a["file_path"],
        start_line=a["start_line"],
        end_line=a["end_line"],
        quote="",
    )


def _ref(allowed: list[dict], i: int = 0) -> str:
    a = allowed[min(i, len(allowed) - 1)]
    return f"[{a['file_path']}:{a['start_line']}]"


def heuristic_narration(schema: type[BaseModel], user: str) -> BaseModel:
    job = _job_from_user(user)
    allowed = _allowed(job)
    refs = job.get("ALLOWED_SYMBOL_REFS", [])
    if not allowed:
        if schema is RMNarration:
            return RMNarration(
                overview="No verified source evidence available.",
                members="",
                methods="",
                configuration="",
                overrides="",
                connectivity="",
                usage_notes="",
            )
        return UMSectionNarration(body="No verified source evidence available.")
    if schema is RMNarration:
        cls = job.get("class_manifest", {})
        name = cls.get("name", "unknown")
        r = lambda i: _ref(allowed, i)  # noqa: E731
        cits = [_cit(allowed, 0)]
        body = {
            "overview": (
                f"`{name}` is a `{cls.get('kind', 'unknown')}` declared in "
                f"`{cls.get('declaration', {}).get('file_path', '?')}` {r(0)}."
            ),
            "members": "",
            "methods": "",
            "configuration": "",
            "overrides": "",
            "connectivity": "",
            "usage_notes": "",
        }
        fields = cls.get("fields", [])
        if fields:
            body["members"] = "\n".join(
                f"- `{f['name']}` ({f.get('type_text', '')}) "
                f"[{f['evidence']['file_path']}:{f['evidence']['start_line']}]"
                for f in fields
            )
            cits.extend(
                Evidence(
                    file_path=f["evidence"]["file_path"],
                    start_line=f["evidence"]["start_line"],
                    end_line=f["evidence"]["end_line"],
                    quote="",
                )
                for f in fields
            )
        methods = cls.get("methods", [])
        if methods:
            body["methods"] = "\n".join(
                f"- `{mth['name']}` ({mth['kind']}) "
                f"[{mth['evidence']['file_path']}:{mth['evidence']['start_line']}]"
                for mth in methods
            )
            cits.extend(
                Evidence(
                    file_path=mth["evidence"]["file_path"],
                    start_line=mth["evidence"]["start_line"],
                    end_line=mth["evidence"]["end_line"],
                    quote="",
                )
                for mth in methods
            )
        if cls.get("config_db"):
            body["configuration"] = "\n".join(
                f"- config_db {a['operation']} key `{a.get('key_literal') or a['key_expr']}` "
                f"[{a['evidence']['file_path']}:{a['evidence']['start_line']}]"
                for a in cls["config_db"]
            )
        if cls.get("overrides"):
            body["overrides"] = "\n".join(
                f"- {o['kind']} override `{o['original_expr']}` -> "
                f"`{o['replacement_expr']}` "
                f"[{o['evidence']['file_path']}:{o['evidence']['start_line']}]"
                for o in cls["overrides"]
            )
        if cls.get("connect_calls"):
            body["connectivity"] = "\n".join(
                f"- `{c['source_expr']}` connects to `{c['target_expr']}` "
                f"[{c['evidence']['file_path']}:{c['evidence']['start_line']}]"
                for c in cls["connect_calls"]
            )
        if job.get("stale"):
            body["usage_notes"] = "Manifest stale; extraction pending."
        return RMNarration(
            **body,
            citations=cits,
            symbol_refs=[r for r in refs[:2]],
        )
    section = job.get("section", "?")
    lines = [f"Content for {section} derived from verified manifests."]
    manifests = job.get("manifests", [])
    shown = 0
    for m in manifests:
        for cls in m.get("classes", []):
            ev = cls["declaration"]
            lines.append(
                f"- `{cls['name']}` ({cls.get('kind', 'unknown')}) "
                f"[{ev['file_path']}:{ev['start_line']}]"
            )
            shown += 1
            if shown >= 5:
                break
        if shown >= 5:
            break
    if section in ("Getting Started", "Build & Regression"):
        for m in manifests:
            for f in m.get("build_facts", []):
                if f["kind"] in ("make_target", "plusarg", "filelist_ref"):
                    lines.append(
                        f"- {f['kind']} `{f['name']}` "
                        f"[{f['evidence']['file_path']}:{f['evidence']['start_line']}]"
                    )
    if section == "Use Cases":
        lines.append("Example configurations only; not verified end-to-end flows.")
    cits = [
        Evidence(
            file_path=a["file_path"],
            start_line=a["start_line"],
            end_line=a["end_line"],
            quote="",
        )
        for a in allowed[:5]
    ]
    return UMSectionNarration(
        body="\n".join(lines),
        citations=cits,
        symbol_refs=[r for r in refs[:2]],
    )


def default_handler(schema: type[BaseModel], system: str, user: str) -> BaseModel:
    if schema is ChunkExtraction:
        return heuristic_extraction(user)
    return heuristic_narration(schema, user)


class FakeModel:
    def __init__(self):
        from docagent.models import ModelStats

        self.stats = ModelStats()
        self.calls: list[tuple[type, str, str]] = []
        self.fail_plan: list[Exception] = []
        self.handler = default_handler

    def invoke_structured(self, schema, system, user):
        self.stats.calls += 1
        self.calls.append((schema, system, user))
        if self.fail_plan:
            raise self.fail_plan.pop(0)
        return self.handler(schema, system, user)
