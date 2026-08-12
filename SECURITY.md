# Security policy

## Supported versions

Until the project reaches a stable release, security fixes are made on the
latest revision of the default branch only.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting feature for this
repository. Do not open a public issue for a suspected vulnerability.

Include a minimal description, affected version or commit, impact, and safe
reproduction steps. Do not include real API keys, proprietary DV source, model
prompts or responses containing sensitive source, or private vault content.

## Scope reminders

`docagent` sends selected source text and source-derived data to the configured
model provider. Credential redaction is best-effort and is not a data-loss
prevention boundary. Users are responsible for choosing a provider and endpoint
approved for the source repository being documented.
