# Project Router (SSOT)

Entry router for claude (CLAUDE.md), codex (AGENTS.md), oh-my-pi (AGENTS.md), and agy (.agent/rules/00-router.md). Keep <=500 tokens with zero code blocks.

## Pointers
- Project invariants: INVARIANTS.md
- Global rules: ~/my-engineering-os/global/rules/ (global-base.md, python-core.md)
- Knowledge & ADRs: ~/my-engineering-os/knowledge/

## Verify via os-run
- Tests: os-run pytest
- Router budget: os-run check-router-budget AGENTS.md
- Layer gate: os-run python3 ~/my-engineering-os/gates/detectors/check_layer_boundary.py .
- Manual fix log: os-capture record --summary "<cause>"

## Skills (~/my-engineering-os/global/skills/)
01-plan-gate, 02-test-first, 03-atomic-impl, 04-impact-check, 05-research-fact, 06-walkthrough, 07-re0-handoff, 08-ssotize-audit, 09-os-capture.
