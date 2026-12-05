# Project Invariants (Tier 2 Contract)

Authoritative domain, architecture, and verification invariants for this repository. Read this file before modifying schemas, public interfaces, or cross-module imports.

## 1. Architectural & Layer Boundaries
- **Domain Purity (`Hard Gate`)**: Modules under `domain/` must never import `infra`, `infrastructure`, or `adapters`.
  - Verify: `os-run python3 ~/my-engineering-os/gates/detectors/check_layer_boundary.py .`
- **Router Budget (`Hard Gate`)**: `AGENTS.md` is a context router only (`<= 500` tokens, zero fenced code blocks). Put concrete examples, SQL/DDL notes, and domain rules here or under `docs/`.
  - Verify: `os-run check-router-budget AGENTS.md`

## 2. State, Data & Concurrency Invariants
- Document non-negotiable state transitions, idempotency keys, and transaction rules below:
  - `[INV-01]` Public API / CLI exit codes and wire payloads remain backward-compatible unless an explicit migration plan is approved (`01-plan-gate`).
  - `[INV-02]` External I/O, filesystem writes, and subprocess calls set explicit timeouts and deterministic error handling.
  - `[INV-03]` Portable paths only — never commit machine-specific home paths or `.envrc.local` secrets.

## 3. Mandatory Verification Commands
- Unit / integration suite: `os-run pytest -q` (replace with project test runner as needed)
- Layer boundary check: `os-run python3 ~/my-engineering-os/gates/detectors/check_layer_boundary.py .`
- Router token budget: `os-run check-router-budget AGENTS.md`

## 4. Escalating Invariant Breaches
When a bug or review uncovers an invariant violation, record it immediately so nightly curation (`os-curate`) promotes a deterministic Hard Gate:
- `os-capture record --severity invariant --summary "<violated invariant>" --bad "<bad pattern>" --good "<safe pattern>"`
