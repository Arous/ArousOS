---
rule_id: global-base
valid_from: 2026-01-01
delete_cond: never
summary: Core rules for claude, codex, oh-my-pi, and agy.
---

# Global Base Rules

Universal engineering rules for claude, codex, oh-my-pi, and agy.

## Two-Tier SSOT
- Tier 1 (~/my-engineering-os) owns shared rules, skills, AST gates, and knowledge.
- Tier 2 repos keep AGENTS.md <=500 tokens without code blocks and put domain contracts in INVARIANTS.md.
- Use ~/my-engineering-os or repo-relative paths; never hardcode machine home paths.

## Verification & Fail-Open Capture
- Run checks via `os-run <cmd>` so failures log to state/events.db and preserve exit codes; clean runs skip DB writes.
- Hooks (`os-capture --hook`) are fail-open (exit 0) and never block execution.
- Log human fixes via `os-capture record --summary "<cause>" --bad "<bad>" --good "<good>"`.

## Execution
- Read INVARIANTS.md before API or import edits; ship verified slices <=200 lines.
