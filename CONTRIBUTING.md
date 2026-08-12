# Contributing

Thanks for helping improve `docagent`.

## Before opening an issue

Search existing issues first. Reduce bugs to a synthetic repository whenever
possible. Do not attach proprietary source code, generated vault content,
credentials, model responses, or runtime reports that may contain sensitive
file names.

Security vulnerabilities should follow `SECURITY.md`, not the public issue
tracker.

## Development setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
```

Run the same checks used in CI:

```bash
ruff check src tests
ruff format --check src tests
pytest
python -m build
check-manifest
```

Tests must not call a real model API. Use `ScriptedModel` or the deterministic
fake model and synthetic Git repositories under `tests/`.

## Changes

Keep changes focused and include tests for changed behavior. Preserve the
project's core guarantees: immutable source snapshots, evidence-backed claims,
no source-repository writes, explicit partial failures, protected Engineer
Notes, review before promotion, and one allowlisted vault commit.

By contributing, you agree that your contribution is licensed under the MIT
License.
