---
rule_id: global-base
valid_from: 2026-01-01
delete_cond: never
summary: Core rules for claude, codex, oh-my-pi, and agy (v2.6 zero-lock-in).
---

# Global Base Rules

Universal rules for claude, codex, oh-my-pi, and agy.

## Zero-Lock-In Tier Split
- Tier 1 (~/my-engineering-os) owns shared rules, skills, AST gates, and host policy.toml.
- Tier 2 project repos stay 100% standalone: AGENTS.md uses standard commands only, never hardcodes os-run or ~/my-engineering-os, and keeps domain contracts in INVARIANTS.md.
- Use relative paths; never embed secrets or home paths.

## 4-Agent Capture Split
- In claude and oh-my-pi, run project commands plainly (PostToolUse / os-capture-ext.ts capture failures passively).
- In codex and agy (no tool hooks), wrap standalone single-command verification gates (`pytest`, `node --test`, `check-repo-sync.mjs`) with `os-run -- <cmd>` when `os-run` is in PATH; never wrap `&&`/pipe chains, builtins, or TTY commands.
- Hooks (`os-capture --hook`) are fail-open (exit 0).

## Rule Retrieval & Manual Capture
- Before edits in a matching stack or project, check `rules-index.md` (`~/my-engineering-os/global/rules/index.md`) and read matching `auto-*.md` rules on demand.
- Log user corrections via `os-capture record --summary "<cause>" --bad "<bad>" --good "<good>"` using relative paths (never secrets or absolute home paths).
- Read INVARIANTS.md before API or import edits; ship verified slices <=200 lines.
