# docagent architecture note

## Control flow

The pipeline is a single deterministic LangGraph `StateGraph`. The model never
chooses tools or routing; every model call is a pure transformation from
bounded input data to a typed Pydantic output.

```mermaid
flowchart TD
    start([START]) --> load["Load config and state<br/>Lock vault; verify clean worktree"]
    load --> capture["Capture source snapshot<br/>Resolve branch to one immutable SHA"]
    capture --> discover{Discover changes}
    discover -->|No changes or pending files| noChanges[Record in-sync report]
    noChanges --> finish([END])

    discover -->|N changed or pending files| extract["Parallel extraction<br/>Git blobs to typed evidence manifests"]
    model[(Configured LLM provider)] --> extract
    extract --> validateEvidence["Validate evidence and anchors<br/>Retry, prune, or mark pending"]
    validateEvidence --> reconcile["Reconcile manifests<br/>Preserve stale evidence; track removals"]
    reconcile --> deltas["Compute semantic deltas"]
    deltas --> connectivity["Build verified connectivity<br/>Literal create and connect facts only"]
    connectivity --> plan["Plan Reference and User Manual updates<br/>Deterministic dependency rules"]
    plan --> narrate["Parallel grounded narration"]
    model --> narrate
    narrate --> assemble["Assemble complete staging vault"]
    assemble --> validateVault["Validate staged vault"]
    validateVault --> preview["Write state, run report, and preview patch"]
    preview --> review{Review gate}
    review -->|Reject| abort["Discard staging<br/>Vault remains unchanged"]
    abort --> finish
    review -->|Approve or --yes| promote["Atomically promote allowlisted paths"]
    promote --> commit["Create one vault Git commit<br/>Record source and run trailers"]
    commit --> finalize["Finalize state and report<br/>Release vault lock"]
    finalize --> finish

    trace[(Optional LangSmith tracing)] -. "graph and model telemetry" .-> extract
    trace -. "run ID, branch, provider, and model metadata" .-> narrate
```

State channels use explicit reducers (`operator.add`) for mapped worker
results; retry counters and feedback are per file, never global. Nodes that can
replay after a checkpoint are idempotent; no non-idempotent side effect exists
before the review gate.

Concurrency defaults to 8 mapped workers and is configured through
`max_concurrency` in the invoke config.

## Checkpoints and resume

LangGraph state is checkpointed to SQLite (`checkpoints.sqlite`, local runtime
only — never committed to the vault). Every run uses `thread_id = run_id`.
Resume re-invokes with the same graph version, run ID, captured SHA, and thread
ID. `promote_and_commit` additionally checks for a `Docagent-Run:` trailer at
vault HEAD, so a crash between commit and finalize cannot produce a duplicate
commit.

## Transaction boundary

1. Acquire the per-vault lock (runtime `locks/`).
2. Capture source SHA, vault HEAD, and protected Engineer Notes blocks.
3. Generate the complete candidate vault in `runs/<id>/staging-vault/`, seeded
   from `git archive HEAD`.
4. Validate staged files (protected-block integrity, index collisions, leaked
   absolute paths, credential patterns, JSON validity).
5. Produce path-level + unified diff preview (`preview.patch`).
6. `interrupt()` for review (skipped with `--yes`).
7. On approval: verify vault HEAD is unchanged (else abort and regenerate),
   promote only planned paths atomically (temp file + rename per file).
8. `git add` the explicit allowlist of changed paths — never `-A`.
9. Commit once: `docs: sync <branch>@<short-sha> (<N> RM, <M> UM, <K> warnings)`
   with `Docagent-Run:` and `Source-Commit:` trailers. The vault commit SHA is
   recorded in the local run report (it cannot be embedded in its own commit).
10. On commit failure the pre-promotion vault content is restored.

The candidate `state.json` (advanced `last_scanned_commit`, pending files,
deprecation ledger, bounded run history) is staged before the review gate so it
is part of the same commit.

## Evidence and trust

Every externally visible technical claim resolves to an `Evidence` span
`(file_path, start_line, end_line, quote)` validated against the exact git blob
that was analyzed. Validation rules V1–V12 cover bounds, exact quote match
(line-ending normalization only), declaration/inheritance/member keyword
presence, config/plusarg exactness, connect/create/override expression
presence, blob identity, anchor coverage (a lexical pre-scan counts classes,
methods, config_db calls, connects, creates, plusargs, make targets, and
filelist refs; missing anchors are validation failures), file disposition, and
schema invariants.

Extraction retries a file at most twice with the exact diagnostics as feedback.
On final failure the best manifest keeps only individually valid claims, notes
get a visible warning, and the file joins `pending_files` for automatic retry
on later syncs. Partial failures never block unrelated files.

Narration output is validated the same way: every citation must map to accepted
evidence and every symbol reference to the symbol table. One narration retry
runs with the exact feedback; remaining unsupported content is removed or moved
under "Needs verification".

## Identity and incremental updates

Symbols are keyed by `(file_path, kind, name, declaration_line)`. Note paths are
allocated once through the tracked `symbol_index.json` (never derived from a
class name alone); collisions receive a stable hash suffix. A rename carries
identity forward only when the declaration evidence match is unambiguous.

Semantic deltas are computed over order-normalized manifests so model ordering
churn cannot regenerate prose. If the same blob SHA yields a materially
different manifest, the run is flagged `model_nondeterminism` for review.

UM regeneration uses deterministic dependency rules (not model proposals):
build/filelist/run-command changes invalidate Getting Started and Build &
Regression; verified connectivity changes invalidate Architecture and
Testbench Components; config_db/config/plusarg changes invalidate Configuration
(and Build & Regression when passed by build machinery); test/sequence changes
invalidate Testcases and Use Cases. When precision is uncertain, more is
invalidated rather than less.

## Connectivity discipline

Connectivity starts from literal `create()` and `.connect()` facts only.
Endpoint existence proves the endpoint, never the relationship. Resolution
proceeds deterministically through the manifest symbol table; ambiguous or
unresolved candidates are rendered under "Needs verification" and never in
prose or diagrams as established fact.

## Known deviations from the letter of the spec

- `docagent validate` takes `--root PATH` for vault selection because `--vault`
  is the scope flag mandated by the CLI contract.
- Graph node set includes `prepare_preview` between validation and the review
  gate so `state.json`, the diff, and the report are all part of the reviewed
  artifact.
- UM/RM links to symbols are appended as a deterministic "Related" list built
  from validated `symbol_refs` through `symbol_index.json`; prose is never
  regex-rewritten.
