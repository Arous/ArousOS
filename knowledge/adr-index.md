# Architecture Decision Records (ADR Index)

Authoritative log of architectural decisions governing **Personal Engineering OS v2.5** (`~/my-engineering-os`).

| ID | Title | Status | Effective | Primary Enforcement |
| :--- | :--- | :--- | :--- | :--- |
| [ADR-001](#adr-001-stdlib-only-core) | Stdlib-Only Core (Python 3.11+) | Accepted | 2026-01-01 | `global/rules/python-core.md`, `lib/common.py` |
| [ADR-002](#adr-002-symlink-tier-1-ssot--worktree-isolation) | Symlink Tier 1 SSOT + Worktree Isolation | Accepted | 2026-01-01 | `bin/os-sync-agents`, `bin/os-curate`, `templates/envrc.template` |
| [ADR-003](#adr-003-90-day-sessionbranch-dedup) | 90-Day Session+Branch Dedup & Tiered Promotion | Accepted | 2026-01-01 | `state/schema.sql` (`v_promotion_candidates`), `bin/os-curate` |
| [ADR-004](#adr-004-zero-rot-auto-synced-docssvghtml) | Zero-Rot Auto-Synced Docs/SVG/HTML | Accepted | 2026-01-01 | `lib/arch_spec.py`, `bin/os-render-docs`, `.git/hooks/pre-commit` |

---

## ADR-001: Stdlib-Only Core

- **Status**: Accepted (`2026-01-01`)
- **Context**: Agent hooks (`PostToolUse`, `os-capture-ext.ts`), CLI wrappers (`os-run`), and git pre-commit gates execute across dozens of project virtualenvs, macOS hosts, Ubuntu servers, and minimal Docker containers. Requiring `pip install` or a background daemon introduces environment drift, cold-start latency, and idle memory overhead.
- **Decision**: Implement the entire Tier 1 runtime (`lib/`, `bin/`, `gates/detectors/`) exclusively with **Python 3.11+ standard library** (`sqlite3`, `ast`, `pathlib`, `subprocess`, `fcntl`, `hashlib`, `json`, `argparse`, `http.server`). External tools (`uvx autofa`, headless agent CLIs) are strictly optional Stage 2 enhancers with deterministic stdlib fallbacks.
- **Consequences**:
  - `0 MB` idle daemon RAM, `~25ms` hook latency, and instant portability across `darwin`, `linux`, and `linux-docker`.
  - Telemetry hooks enforce strict fail-open semantics (`sys.exit(0)` on any internal exception), while `connect_db()` automatically degrades from `WAL` to `TRUNCATE` on bind mounts.

---

## ADR-002: Symlink Tier 1 SSOT + Worktree Isolation

- **Status**: Accepted (`2026-01-01`)
- **Context**: Copying prompts, `CLAUDE.md`, `AGENTS.md`, and skills across 4 agents (`claude`, `codex`, `oh-my-pi`, `agy`) and multiple repositories causes immediate configuration drift. Conversely, letting a background curator edit `~/my-engineering-os` directly risks corrupting an active interactive coding session.
- **Decision**:
  1. Treat `~/my-engineering-os` as the single Tier 1 SSOT linked into agent homes (`os-sync-agents`, defaulting to non-destructive `safe` mode) and Tier 2 project routers (`os-init-project` relative symlinks `CLAUDE.md -> AGENTS.md` and `.agent/rules/00-router.md -> ../../AGENTS.md`).
  2. Isolate all Stage 2 nightly curation edits inside a temporary git worktree (`/tmp/os-curate-<YYYYMMDD>-<PID>`) on branch `curate/YYYY-MM-DD-HHMM`, guaranteed to be pruned in `finally`, and gated behind morning human approval (`os-review`).
  3. Isolate concurrent Tier 2 project worktrees via branch-scoped `OS_WORKTREE_STATE` in `templates/envrc.template`.
- **Consequences**:
  - Zero copy-paste drift across all 4 agents; live interactive workspaces are never mutated behind the user's back.

---

## ADR-003: 90-Day Session+Branch Dedup

- **Status**: Accepted (`2026-01-01`)
- **Context**: Within a single debugging loop, an agent may hit the same test or lint failure 5 times in 2 minutes. Promoting every raw failure count into global rules floods context windows with one-off noise.
- **Decision**: Normalize error output into deterministic `<code_or_error>:<12hex>` fingerprints (`normalize_fingerprint`) and measure recurrence in `v_promotion_candidates` over a rolling **90-day window** by `COUNT(DISTINCT session_id || '::' || git_branch)`:
  - **1 distinct `(session, branch)` hit**: remain `open` for observation; auto-expire after 90 days in Stage 1 (`0` tokens).
  - **2 distinct hits**: synthesize a `Soft Rule` (`global/rules/auto-*.md` with `delete_cond`) and deduplicate into `knowledge/anti-patterns.md` (`paperthin ssotize`).
  - **3+ distinct hits or `severity = 'invariant'`**: synthesize an executable `Hard Gate` (`gates/detectors/auto_*.py`) and retire any redundant soft rule.
- **Consequences**:
  - Retry loops inside one branch/session count as a single signal, ensuring only genuine cross-session/cross-branch patterns earn context or gate budget.

---

## ADR-004: Zero-Rot Auto-Synced Docs/SVG/HTML

- **Status**: Accepted (`2026-01-01`)
- **Context**: Hand-maintained architecture diagrams, inventory counts, and dashboards inevitably drift from actual repository files, while external JS/CSS CDNs break offline viewing and leak network requests.
- **Decision**:
  1. Generate `README.md`, 4 pure SVG 1.1 UML/architecture diagrams (`docs/assets/*.svg`, zero `<script>`/`<foreignObject>`/external URLs), and the self-contained interactive dashboard (`docs/dashboard/index.html`) deterministically from disk via `lib/arch_spec.py` and `bin/os-render-docs`.
  2. Stamp artifacts with a content-derived 7-char `spec_hash` (excluding timestamps and runtime DB files) and write via `write_atomic_if_changed`.
  3. Decouple volatile runtime counters into gitignored `state/live_metrics.js` (`os-render-docs --live-only`), enforce `check-router-budget` + `os-render-docs --stage` in `.git/hooks/pre-commit`, and purge obsolete rules via `delete_cond` metadata in `os-curate`.
- **Consequences**:
  - Documentation, UML diagrams, and the offline dashboard remain byte-for-byte synchronized with disk state with zero timestamp churn.
