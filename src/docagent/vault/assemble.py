from __future__ import annotations

from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .. import GENERATOR_VERSION, MANIFEST_SCHEMA_VERSION, TEMPLATE_VERSION
from ..narration.reference import NarrationResult, RMJob
from ..paths import sanitize_component
from ..schemas.manifest import ClassManifest, FileManifest
from ..state import SymbolIndex

TEMPLATE_DIR = Path(__file__).parent.parent / "templates"

_env = Environment(
    loader=FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=select_autoescape(disabled_extensions=("j2",)),
    keep_trailing_newline=True,
    trim_blocks=False,
    lstrip_blocks=False,
)

NONE_TEXT = "_None documented._"


def render_frontmatter(data: dict) -> str:
    return "---\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True) + "---\n"


def render_rm_note(
    job: RMJob,
    cls: ClassManifest,
    narration: NarrationResult,
    head_commit: str,
    uvc: str,
    related_lines: list[str],
    extra_warnings: list[str],
) -> str:
    template = _env.get_template("reference.md.j2")
    frontmatter = {
        "type": "reference",
        "symbol_id": cls.symbol_id,
        "class": cls.name,
        "qualified_name": cls.qualified_name or cls.name,
        "uvc": uvc,
        "kind": cls.kind,
        "extends": cls.extends,
        "file": job.manifest.declaration.file_path,
        "source_commit": head_commit,
        "manifest_schema": MANIFEST_SCHEMA_VERSION,
        "generator_version": GENERATOR_VERSION,
        "template_version": TEMPLATE_VERSION,
        "deprecated": job.deprecated,
        "stale": job.stale,
        "tags": ["reference"] + ([f"uvc/{uvc}"] if uvc else []),
    }

    def sec(name: str) -> str:
        return narration.body.get(name, "").strip() or NONE_TEXT

    warning_lines = [f"> [!warning] {w}" for w in extra_warnings]
    if job.stale:
        warning_lines.insert(
            0, "> [!warning] Manifest for this file is stale; re-extraction pending."
        )
    if job.deprecated and job.removal_note:
        warning_lines.insert(0, f"> [!warning] {job.removal_note}")
    return template.render(
        frontmatter=render_frontmatter(frontmatter),
        name=cls.name,
        file=job.manifest.declaration.file_path,
        short_sha=head_commit[:12],
        warnings="\n".join(warning_lines),
        overview=sec("overview"),
        members=sec("members"),
        methods=sec("methods"),
        configuration=sec("configuration"),
        overrides=sec("overrides"),
        connectivity=sec("connectivity"),
        usage_notes=sec("usage_notes"),
        related="\n".join(related_lines),
    )


def render_um_note(
    section: str,
    narration: NarrationResult,
    head_commit: str,
    related_lines: list[str],
) -> str:
    template = _env.get_template("user_manual/section.md.j2")
    frontmatter = render_frontmatter(
        {
            "type": "user-manual",
            "section": section,
            "source_commit": head_commit,
            "generator_version": GENERATOR_VERSION,
            "template_version": TEMPLATE_VERSION,
        }
    )
    body = narration.body.get("body", "").strip() or NONE_TEXT
    return template.render(
        frontmatter=frontmatter,
        section=section,
        short_sha=head_commit[:12],
        body=body,
        related="\n".join(related_lines),
    )


def render_glossary(index: SymbolIndex, manifests: dict[str, FileManifest]) -> str:
    template = _env.get_template("glossary.md.j2")
    entries = []
    names: dict[str, str] = {}
    for m in manifests.values():
        for cls in m.classes:
            names[cls.symbol_id] = cls.name
        for u in m.design_units:
            names[u.symbol_id] = u.name
    for sid in sorted(index.notes):
        entries.append(
            {
                "symbol_id": sid,
                "name": names.get(sid, sid.split("::")[2] if "::" in sid else sid),
                "note": index.notes[sid],
            }
        )
    return template.render(entries=entries)


def render_home(
    branch: str,
    head_commit: str,
    symbol_count: int,
    sections: list[str],
    pending: list[str],
    deprecated: list[str],
) -> str:
    template = _env.get_template("home.md.j2")
    return template.render(
        branch=branch,
        head_commit=head_commit,
        short_sha=head_commit[:12] if head_commit else "",
        symbol_count=symbol_count,
        sections=sections,
        pending=pending,
        deprecated=deprecated,
    )


def desired_note_path(cls: ClassManifest, uvc: str) -> str:
    folder = sanitize_component(uvc) if uvc else "_misc"
    return f"Reference Manual/{folder}/{sanitize_component(cls.name)}.md"


def uvc_for(manifest: FileManifest) -> str:
    if manifest.package:
        pkg = manifest.package
        return pkg[:-4] if pkg.endswith("_pkg") else pkg
    parts = manifest.file_path.split("/")
    if parts and parts[0] == "uvc" and len(parts) > 2:
        return parts[1]
    return ""
