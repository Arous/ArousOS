# Project Router (SSOT)

Shared entry router for coding agents (`CLAUDE.md` -> `AGENTS.md`). Keep concise (<= 500 proxy tokens) with zero fenced code blocks; put detailed contracts in `INVARIANTS.md` or `docs/`.

## Pointers
- Project invariants: `INVARIANTS.md`
- Architecture & domain docs: `docs/`

## Verification Commands
- Tests: `pytest -q` (or project runner such as `npm test`)
- Diff hygiene: `git diff --check`
- Lint / static checks: run the repository's configured linter or typechecker before committing

## Working Rules
- Read `INVARIANTS.md` before schema, API, or import changes.
- Ship small, independently verified slices with regression tests for bug fixes.
- Never commit secrets, credentials, or machine-specific home paths.
