# ArousOS v2.6 — AI-Native Personal Engineering OS

`v2.6` `Zero-Lock-In` `Spec #fdced77` `Rules: 2` `Skills: 10` `Hard Gates: 1` `Proposals: 1` `Tests: 2` `Router Budget: 179/500 warn · 800 hard proxy tok (PASS)` `Python 3.11+ Stdlib` `macOS · Ubuntu · Docker` `Agents: claude · codex · oh-my-pi · agy`

Zero-Lock-In 2-Tier Single Source of Truth (`~/my-engineering-os` + host `~/.config/engineering-os/policy.toml`) for **Claude Code**, **Codex**, **Oh-My-Pi**, and **Antigravity**. Built 100% on the Python 3.11+ standard library with non-destructive `--adopt` onboarding (`0B` target repo writes), pre-storage secret/home-path redaction, worktree-invariant `project_id` tracking, indexed rule retrieval (`global/rules/index.md`), and stack-branched `/tmp` nightly curation.

## Visual Architecture Gallery

All diagrams below are deterministically regenerated from disk by `bin/os-render-docs` on every commit.

### System Overview
![Architecture Overview](docs/assets/00-architecture-overview.svg)

### UML 2.5 Composite Structure (`cmp`)
![UML Composite Structure](docs/assets/01-uml-composite-structure.svg)

### UML 2.5 Activity & Swimlanes (`act`)
![UML Activity Diagram](docs/assets/02-uml-activity-swimlane.svg)

### UML 2.5 State Machine (`stm` — 90d Dedup, Doc Rot GC & Proposals)
![UML State Machine](docs/assets/03-uml-state-machine.svg)

## Interactive Local HTML Dashboard

Open the 100% self-contained interactive blueprint dashboard (with live SQLite telemetry, 3-tab clickable UML 2.5 viewer, load simulator, 2-Tier code inspector, and one-click prompt copy deck):

- Local file: [docs/dashboard/index.html](docs/dashboard/index.html)
- Desktop quick launch: `os-dashboard`
- Headless Linux / Docker HTTP mode: `os-dashboard --serve --port 8787`

## Auto-Synced Repository Inventory

<!-- AUTO-INVENTORY:START -->
- **Spec Hash:** `#fdced77` (`44` source files)
- **Router Budget (`templates/AGENTS.router.md`):** `179 proxy tok` (`500 warn · 800 hard · 1200 abs max`, `stdlib-bpe-proxy-v2`) · `0 fenced blocks` · **PASS**
- **Rule Index (`global/rules/index.md`):** `present` (`1` entries · `171 / 350 proxy tok`)

### Global Rules (`global/rules/*.md`)

| Rule | File | Proxy Tokens | `delete_cond` | Summary |
| --- | --- | ---: | --- | --- |
| `global-base` | `global/rules/global-base.md` | 347 | `never` | Core rules for claude, codex, oh-my-pi, and agy (v2.6 zero-lock-in). |
| `python-core` | `global/rules/python-core.md` | 939 | `python>=3.13` | Python 3.11+ stdlib-only patterns for zero-dependency CLIs, SQLite WAL resilience, atomic writes, and fail-open hooks. |

### Rule Index & Host Templates (`global/rules/index.md`, `templates/*`)

| Artifact | File | Proxy Tokens | Summary |
| --- | --- | ---: | --- |
| `rules-index` | `global/rules/index.md` | 171 | Compact on-demand index of shared baseline and promoted auto rules. |
| `AGENTS.router.md` | `templates/AGENTS.router.md` | 179 | Shared entry router for coding agents (CLAUDE.md -> AGENTS.md). Keep concise (<= 500 proxy tokens) with zero fenced code blocks;… |
| `INVARIANTS.template.md` | `templates/INVARIANTS.template.md` | 436 | Authoritative domain, architecture, and verification invariants for this repository. Read this file before modifying schemas, pub… |
| `env.sh.template` | `templates/env.sh.template` | 190 | Personal Engineering OS — Shared Shell Environment |
| `envrc.template` | `templates/envrc.template` | 442 | Personal Engineering OS — Git Worktree & Branch-Isolated Environment (.envrc) |
| `policy.toml.template` | `templates/policy.toml.template` | 318 | ArousOS v2.6 Host-Only Policy Configuration |

### Control Skills (`global/skills/*/SKILL.md`)

| Skill ID | Category | Proxy Tokens | Summary |
| --- | --- | ---: | --- |
| `01-plan-gate` | `planning` | 496 | ① 설계·인터페이스 우선 승인 — Use before multi-file edits, schema/API changes, or ambiguous tasks to lock scope, public signatures, and inva… |
| `02-test-first` | `testing` | 470 | ② 구현 대신 테스트 케이스 우선 리뷰 — Use before implementing features or fixing bugs to author failing Red tests covering happy, boundary, and… |
| `03-atomic-impl` | `implementation` | 467 | ③ 200줄 이내 커밋 단위 분할 구현 — Use when writing production code to land self-contained, independently verified slices under 200 diff lin… |
| `04-impact-check` | `verification` | 496 | ④ 사이드 이펙트 요약 및 자가 검증 — Use before committing, merging, or declaring done to audit caller blast radius, Hard Gates, router token b… |
| `05-research-fact` | `research` | 517 | ⑤ 추측 금지 코드베이스 팩트 조사 — Use when diagnosing bugs, exploring unfamiliar code, or answering architecture questions strictly from file… |
| `06-walkthrough` | `comprehension` | 495 | ⑥ 멘탈 모델 복구용 실행 경로 역추적 — Use after rapid AI edits or when onboarding onto complex logic to trace end-to-end execution, state mutat… |
| `07-re0-handoff` | `handoff` | 458 | ⑦ paperthin re0-git 커밋 인계 + 브랜치 스냅샷 — Use when ending a session, switching agents, or compacting context to emit a zero-ambiguity… |
| `08-ssotize-audit` | `curation` | 516 | paperthin ssotize 중복 문서 단일화 — Use when rules, anti-patterns, or AGENTS.md accumulate duplicate prose or stale instructions that m… |
| `09-os-capture` | `capture` | 595 | 수동 교정 시 4대 에이전트 공용 캡처 지침 — Use immediately whenever the user corrects an agent assumption, code pattern, or invariant violation t… |
| `10-efficiency-audit` | `optimization` | 495 | ⑩ 범용 10배 효율화 감사·실행 — Run Read-Only 4-Stream forensic audit (tokens, turns, monoliths, I/O, bundles, OS friction) on every 10 PRs… |

### Hard Gates (`gates/detectors/*.py`)

| Detector | File | Summary |
| --- | --- | --- |
| `check_layer_boundary` | `gates/detectors/check_layer_boundary.py` | Hard Gate AST detector: block domain modules from importing infra, infrastructure, or adapters. |

### Proposals (`gates/proposals/*.md`)

| Proposal | Kind | File | Proxy Tokens | Summary |
| --- | --- | --- | ---: | --- |
| `README` | `guide` | `gates/proposals/README.md` | 683 | gates/proposals/ stores reviewable native test and check specifications generated by os-curate when a repeated failure (distinct_… |

### CLI Executables (`bin/*`)

| Command | Executable | Summary |
| --- | --- | --- |
| `check-router-budget` | `yes` | Validate AGENTS.md / AGENTS.router.md calibrated proxy budgets and zero-fence rule. |
| `install-scheduler` | `yes` | Install, inspect, or uninstall the 04:00 daily os-curate scheduler (launchd / systemd / cron). |
| `os-capture` | `yes` | Fail-open multi-agent error & learning capture CLI for Engineering OS. |
| `os-curate` | `yes` | 2-Stage Nightly Curator: 0-token SQLite/Doc-Rot Stage 1 + isolated worktree Stage 2. |
| `os-dashboard` | `yes` | Refresh live SQLite metrics and open or serve the ArousOS interactive HTML dashboard. |
| `os-efficiency-check` | `yes` | Zero-token 10-PR efficiency audit watermark evaluator & diagnostic packet builder. |
| `os-init-project` | `yes` | Adopt or scaffold Tier 2 project workspaces with zero-lock-in host registration. |
| `os-render-docs` | `yes` | Deterministically render ArousOS SVGs, HTML dashboard, README.md, and live metrics. |
| `os-review` | `yes` | Human-in-the-loop review gate for nightly curate/* branches. |
| `os-run` | `yes` | Universal command wrapper that captures non-zero failures into SQLite. |
| `os-sync-agents` | `yes` | Synchronize ArousOS CLI tools, rules, skills, hooks, and shell env across 4 agents. |

### Test Suite (`tests/*.py`)

| Test Module | File | Lines | Summary |
| --- | --- | ---: | --- |
| `test_efficiency_audit` | `tests/test_efficiency_audit.py` | 261 | Stdlib unittest suite for 10-efficiency-audit skill and os-efficiency-check CLI. |
| `test_v26_adoption_and_capture` | `tests/test_v26_adoption_and_capture.py` | 1318 | Isolated stdlib unittest suite for ArousOS v2.6 zero-lock-in adoption, capture, and curation. |
<!-- AUTO-INVENTORY:END -->

## Quickstart (v2.6 Zero-Lock-In)

### 1. Bootstrap Tier 1 SSOT & Host Policy (`~/my-engineering-os`)

```bash
cd ~/my-engineering-os
./bin/os-sync-agents --mode safe
source ~/.config/engineering-os/env.sh
install-scheduler
```

### 2. Adopt an Existing Repo (Zero Repo Writes) or Scaffold New

```bash
# Host-only adoption (registers canonical project_id in ~/.config/engineering-os/policy.toml; 0B repo edits)
os-init-project --adopt /path/to/your-project

# Optional local staged-blob pre-commit guard (preserves pre-commit.user)
os-init-project --adopt --install-hook /path/to/your-project

# Optional standalone scaffolding for new repositories (0 os-run refs in AGENTS.md)
os-init-project --scaffold /path/to/new-project
```

### 3. Nightly Curation, Morning Review & Local Dashboard

```bash
os-curate --dry-run          # Inspect 90d candidates & stack routing (AST vs proposals)
os-review status             # Inspect pending curate/* PR branches
os-review apply <branch>     # Merge approved PR & rebuild global/rules/index.md
os-dashboard                 # Open local dashboard (or --serve --port 8787 headless)
```

## CLI Cheatsheet

| Command | Purpose |
| --- | --- |
| `os-sync-agents [--mode safe\|replace]` | Seed `policy.toml`, symlink `~/.local/bin/*`, sync `global-base.md` + `rules-index.md` across 4 agents |
| `os-init-project --adopt [dir]` | Host-only adoption in `policy.toml` (`0B` repo edits); `--install-hook` adds staged-blob guard preserving `pre-commit.user` |
| `os-run [--] <cmd...>` | Selective wrapper (`OS_RUN_ACTIVE=1`), applies `policy.toml` filters & `redact()`, logs `rc != 0` to `state/events.db` |
| `os-capture --hook` / `os-capture record ...` | Fail-open (`exit 0`) capture with `OS_RUN_ACTIVE=1` dedup, `policy.toml` filtering, `project_id`, and `redact()` |
| `os-curate [--dry-run] [--offline]` | 2-Stage `/tmp` worktree curator: Python -> `gates/detectors/auto_*.py`, Non-Python -> scoped rule + `gates/proposals/*.md` |
| `os-review status\|diff\|apply\|reject` | Morning PR gate: inspect, merge (`--no-ff`), rebuild `global/rules/index.md`, or reject `curate/*` branches |
| `os-render-docs [--stage\|--check\|--live-only]` | Deterministically regenerate SVGs, dashboard HTML, `README.md`, or refresh live DB metrics |
| `os-dashboard [--serve] [--port 8787] [--no-open]` | Refresh live metrics and open/serve `docs/dashboard/index.html` |
| `check-router-budget [--stdin] [--project-id ID] [file]` | Verify `500 warn / 800 hard / 1200 abs max` proxy budget (`policy.toml` bounds, ignores HTML comments, 0 code blocks) |
| `install-scheduler [--status\|--uninstall]` | Install/inspect OS-native 04:00 scheduler (`launchd` / `systemd` / `cron`) |
