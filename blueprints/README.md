# Engineering OS Blueprints — Architecture & Onboarding Guide

`blueprints/` documents how **Personal Engineering OS v2.5** separates universal agent knowledge (**Tier 1 SSOT**) from day-to-day repositories (**Tier 2 Project Workspaces**), routes a single source of truth across 4 coding agents, and evolves rules safely via a **2-Stage Nightly Curation** pipeline.

---

## 1. Tier 1 SSOT vs. Tier 2 Project Workspaces

| Dimension | Tier 1: Global SSOT (`~/my-engineering-os`) | Tier 2: Project Workspace (`<project-repo>`) |
| :--- | :--- | :--- |
| **Role** | Canonical home for universal rules, 9-skill deck, AST Hard Gates, knowledge ledger, and SQLite telemetry | Lean application or library repository with minimal context overhead |
| **Always-Loaded Context** | `global/rules/global-base.md` (`< 400` tokens) | `AGENTS.md` router (`<= 500` tokens, **zero** fenced code blocks) |
| **On-Demand Reference** | `global/rules/*.md`, `knowledge/anti-patterns.md`, `knowledge/adr-index.md` | `INVARIANTS.md` (domain boundaries, schema contracts, verification commands) |
| **Executable Enforcement** | `gates/detectors/*.py`, `bin/check-router-budget`, `bin/os-render-docs --check` | `.git/hooks/pre-commit` + `os-run <test-or-gate-cmd>` |
| **Isolation Model** | Read-only symlinks into agent homes; curated only via ephemeral `/tmp` git worktrees | Per-branch worktree state (`OS_WORKTREE_STATE`) via `.envrc` |

### Bootstrap Flow (`os-init-project`)
Running `os-init-project /path/to/repo` provisions a Tier 2 workspace in seconds:
1. Materializes `AGENTS.md` from `~/my-engineering-os/templates/AGENTS.router.md` and verifies `check-router-budget`.
2. Creates relative symlinks so every agent reads the exact same router:
   - `CLAUDE.md -> AGENTS.md`
   - `.agent/rules/00-router.md -> ../../AGENTS.md`
3. Seeds `INVARIANTS.md` and `.envrc` (from `templates/`) without overwriting existing project customizations.
4. Installs a `.git/hooks/pre-commit` guard running `check-router-budget AGENTS.md`.

---

## 2. Four-Agent Shared Routing (`claude`, `codex`, `oh-my-pi`, `agy`)

`bin/os-sync-agents` wires all 4 coding agents to `~/my-engineering-os` (defaulting to non-destructive `--mode safe`, which preserves existing user rules/skills while linking Engineering OS pointers and skills):

- **Claude Code (`~/.claude`)**: links `global/skills/*`, connects `CLAUDE.md` to `global/rules/global-base.md`, and merges a fail-open `PostToolUse` (`Bash`) hook invoking `os-capture --hook --agent claude`.
- **Codex CLI (`~/.codex`)**: links `global/skills/*` and `AGENTS.md` while leaving `config.toml` untouched.
- **Oh-My-Pi / Pi (`~/.omp/agent`, `~/.pi/agent`)**: links `global/skills/*`, `AGENTS.md`, and `extensions/os-capture-ext.ts -> ~/my-engineering-os/adapters/oh-my-pi/os-capture-ext.ts` (listening to both `tool_result` and `tool_execution_end`).
- **Antigravity (`~/.gemini/antigravity`)**: links `global/skills/*` and `AGENTS.md` (plus `.agent/rules/00-router.md` inside Tier 2 workspaces).

Across all 4 agents:
- **Command Verification (`os-run`)**: wrapping commands with `os-run <cmd>` streams stdout/stderr live, touches nothing on `exit 0`, and records structured failure telemetry on non-zero exit while returning the child's exact exit code.
- **Manual Correction (`09-os-capture`)**: human design/code corrections are recorded with `os-capture record --summary "..." --bad "..." --good "..."`.

---

## 3. Two-Stage Nightly Curation (`os-curate` -> `os-review`)

Scheduled at `04:00` local time via `bin/install-scheduler` (`launchd` on macOS, `systemd --user` timer on Linux, `crontab` fallback on Docker/headless Linux):

### Stage 1 — Zero-Token Deterministic Triage (`< 0.15s`, `0` LLM tokens)
1. Acquires a non-blocking lock (`/tmp/os-curate.lock`) so overlapping runs exit cleanly.
2. Marks single-hit `open` events older than 90 days as `expired`.
3. Evaluates Doc Rot metadata (`delete_cond:`, `valid_until:`, `referenced_paths:`) across `global/rules/*.md` and `rule_registry`.
4. Queries `v_promotion_candidates` over a 90-day window deduplicated by `COUNT(DISTINCT session_id || '::' || git_branch)`.
5. **Fast Exit**: if `0` candidates and `0` Doc Rot items exist, exits `0` immediately without creating a git worktree or invoking any model.

### Stage 2 — Isolated Worktree Promotion & Morning PR Gate
When actionable items exist, `os-curate` checks out a temporary git worktree (`/tmp/os-curate-<YYYYMMDD>-<PID>`) on branch `curate/YYYY-MM-DD-HHMM`:
- **2 Distinct Hits (`Soft Rule + ssotize`)**: synthesizes `global/rules/auto-<slug>.md` (with `delete_cond` and Bad/Good snippets) and deduplicates a canonical entry into `knowledge/anti-patterns.md` (using `OS_HEADLESS_CHAIN` when online or deterministic stdlib synthesis when `--offline`).
- **3+ Distinct Hits or `severity = 'invariant'` (`Hard Gate`)**: promotes the pattern into an executable Python AST/CLI detector under `gates/detectors/auto_<slug>.py` (optionally assisted by `uvx autofa`), retiring any superseded soft rule.
- **Zero-Rot Sync & Cleanup**: runs `os-render-docs --stage` inside the worktree, commits the snapshot, marks candidate events `staged`, refreshes `state/live_metrics.js`, and removes the `/tmp` worktree inside a `finally` block.
- **Human Morning Gate (`os-review`)**: nothing lands on `main` unreviewed. Run `os-review status`, `os-review diff`, and `os-review apply <branch>` (or `os-review reject <branch>`).

---

## 4. Authoring New Blueprints
When adding language or stack blueprints under `blueprints/<stack>/`:
1. Keep any project router snippet free of fenced code blocks and well within the `500`-token ceiling.
2. Declare explicit `valid_from` and `delete_cond` metadata on stack rules so version upgrades self-clean automatically.
3. Pair architectural boundaries with stdlib `ast` Hard Gates in `gates/detectors/` whenever static detection is feasible.
