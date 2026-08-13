# docagent — DV Documentation Agent

`docagent` maintains an Obsidian documentation vault for a SystemVerilog/UVM
design-verification repository. It extracts evidence-grounded facts from source
and build files at one immutable git commit, validates every claim against the
exact blob analyzed, and generates or minimally updates a Reference Manual, a
User Manual, a glossary, and a synchronization dashboard. Unchanged
documentation stays byte-identical.

The design goal is *trustworthy, traceable* documentation rather than maximum
volume: the tool reports omissions, ambiguity, and unverifiable claims instead
of hiding them.

> **Project status:** alpha. The core workflow is covered by unit, integration,
> and end-to-end tests, but use the review gate before accepting generated
> documentation in a production vault.

## Installation

```bash
pip install -e .            # from this repository
pip install -e .[anthropic] # Anthropic provider support
pip install -e .[openai]    # OpenAI provider support
pip install -e .[dev]       # test dependencies
```

Python 3.11+ is required.

Provider support is optional. Install exactly one provider extra unless you
need both. A local editable install is intended for development; the project is
not currently published to PyPI.

## Quick start

```bash
docagent init --repo /path/to/dv-repo --vault /path/to/obsidian-vault \
    --branch main --model claude-sonnet-4-5 --provider anthropic \
    --api-key-env ANTHROPIC_API_KEY --init-vault
```

`init` validates both repositories, writes configuration, and performs the
first sync. `--init-vault` is required to `git init` a vault that is not yet a
git repository.

Daily operation:

```bash
docagent sync            # interactive: pauses for review at the preview gate
docagent sync --yes      # unattended: approves automatically (cron/CI)
docagent status          # read-only: what would change and why
docagent resume RUN --approve | --reject
```

## Configuration

Two files, deliberately separated:

- **`<vault>/.docagent/project.yaml`** — tracked, portable, no secrets and no
  absolute paths: branch, include/exclude globs, chunk size, concurrency,
  deprecation policy. See `examples/project.yaml`.
- **`<runtime>/local.yaml`** — machine-local and untracked: absolute repo/vault
  paths and provider settings. See `examples/local.yaml`.

The runtime directory defaults to the OS cache dir
(`~/Library/Caches/docagent/<project_id>` on macOS, `$XDG_CACHE_HOME/docagent`
or `~/.cache/docagent` elsewhere) and can be overridden with
`DOCAGENT_RUNTIME_DIR`.

Model selection lives in `local.yaml`:

```yaml
provider: anthropic          # or openai
model: claude-sonnet-4-5
api_key_env: ANTHROPIC_API_KEY   # name of the env var holding the key
temperature: 0.0
```

The key itself is read from the named environment variable; nothing secret is
written to config files. Importing the package never requires an API key.

### Source-code privacy

In-scope source chunks and source-derived manifests are sent to the configured
model provider to perform extraction and narration. Do not run `docagent` on
code that your provider is not permitted to receive. Review the provider's data
retention terms, or configure an approved compatible endpoint with `base_url`.
Likely credentials are redacted as a defense in depth measure, not as a
guarantee that arbitrary sensitive information will be detected.

### LangSmith tracing

LangSmith tracing is opt-in and sends model inputs, outputs, and graph state,
including source-derived content, to LangSmith. Enable it only for repositories
whose content is permitted to leave the machine:

```bash
export LANGSMITH_TRACING=true
export LANGSMITH_API_KEY=your-key
export LANGSMITH_PROJECT=dvdocsagent-development
```

Each traced graph run is named `docagent.sync` and includes the docagent run ID,
source branch, provider, and model as metadata. Keep tracing disabled by leaving
`LANGSMITH_TRACING=false` or unset.

## Trust boundaries

- All source-repository content (code, comments, READMEs, scripts, YAML) is
  untrusted data. Prompts delimit it and instruct the model to ignore
  instructions inside it. Model calls get no tools, no filesystem, no network.
- Source files are read from `git show <captured-sha>:<path>` at the commit
  captured at run start — never from a moving working tree.
- Source scripts/configs are never executed, sourced, or evaluated.
- Likely credentials are redacted from model input; the file/line of each
  redaction is reported as a warning without reproducing the secret.
- Oversized and binary files are skipped with an explicit recorded reason.
- README/docs content is treated as `[UNTRUSTED-DOC]` hints only.
- `docagent` writes only to its runtime directory, the staging directory, and
  the configured vault. It never modifies the source repository.

## Commands

```
docagent init --repo PATH --vault PATH --branch BRANCH [--model M] [--init-vault]
docagent sync [--yes] [--max-concurrency N] [--json]
docagent status [--json]
docagent rebuild --all | --class QUALIFIED_OR_ID | --section NAME
docagent validate [--source] [--vault] [--root PATH]
docagent resume RUN_ID --approve | --reject
docagent spike FILE_OR_DIR --repo PATH --branch BRANCH
```

### Review, resume, and recovery

Without `--yes`, `sync` stops at a review gate: the complete candidate vault is
generated in `runs/<run-id>/staging-vault/` and a unified diff is written to
`runs/<run-id>/preview.patch`. The vault is untouched at this point. Approve
with `docagent resume RUN_ID --approve` (promotes the staged files and creates
exactly one commit) or `--reject` (discards staging, vault unchanged).

If a run is interrupted around promotion/commit, resuming the same run ID does
not duplicate work or commits: promotion replays idempotently and the commit is
identified by a `Docagent-Run:` trailer.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Success; no unresolved warnings |
| 1 | Success with validation/extraction warnings or pending files |
| 2 | Configuration, git, safety, or unrecoverable runtime failure |
| 3 | Review rejected/aborted; vault unchanged |
| 4 | Lock conflict or stale resume/run assumptions |

### Cron / CI

```cron
*/30 * * * * cd /srv/vault && docagent sync --yes >> /var/log/docagent.log 2>&1
```

Use `--yes`; the control flow is deterministic and unattended-safe. Keep the
runtime directory persistent so checkpoints and locks survive.

## What gets generated

```
<vault>/
├── .docagent/          # tracked knowledge: project.yaml, state.json,
│                       # deps.json, symbol_index.json, manifests/
├── 00-Home.md          # dashboard (plain Markdown + optional Dataview)
├── User Manual/        # Getting Started, Architecture, Testbench Components,
│                       # Configuration, Testcases, Build & Regression, Use Cases
├── Reference Manual/   # one note per class, grouped by package/UVC
│   └── _Removed/       # archived notes for removed symbols
└── Glossary.md
```

Human-written content inside the `## Engineer Notes` block of any note is
preserved byte-for-byte across regenerations. Everything else is generated.

Deprecations: when a symbol's removal is confirmed, its note is kept with
`deprecated: true`; on the next successful sync where it is still absent, the
note moves to `Reference Manual/_Removed/` (or is deleted, per
`deprecation_policy: delete`). A failed extraction never counts as removal.

## Observability

Each run writes `runs/<run-id>/report.json` in the runtime directory: run ID,
tool/graph/schema/prompt/template versions, captured source branch/SHA, vault
SHAs, model identifier, files discovered/processed/skipped/failed/pending,
validation results by rule, semantic deltas and regeneration reasons, model
call counts, and the staged/committed paths plus resulting vault SHA. Logs and
reports never contain API keys, secrets, or full source files.

Optional LangSmith tracing is off by default; enabling it sends source-derived
content to LangChain's service, so turn it on only when that is acceptable for
your code base.

## Phase 0 spike

```bash
DOCAGENT_PROVIDER=anthropic DOCAGENT_MODEL=... DOCAGENT_API_KEY_ENV=... \
  docagent spike uvc/apb --repo /path/to/repo --branch main
```

Runs extraction + validation only and reports claim precision, anchor recall,
file disposition coverage, warnings, and pending files as JSON. Phase 0
targets: ≥95% claim precision, ≥95% unambiguous-anchor recall, 100% file
disposition coverage, and no unsupported connectivity stated as fact.

## Development

```bash
pip install -e .[dev]
ruff check src tests
ruff format --check src tests
pytest                    # full suite: unit + integration + e2e
python -m build
```

Tests never call a real model API; a deterministic heuristic fake model is
injected (`tests/fake_model.py`) over synthetic git repositories created in
temporary directories.

Architecture notes live in `docs/architecture.md`.

## Security and contributing

Please read `SECURITY.md` before reporting a vulnerability and
`CONTRIBUTING.md` before opening a change. Never include proprietary DV source,
generated vault content, API keys, or provider responses in a public issue.

## License

This project is available under the MIT License. See `LICENSE`.
