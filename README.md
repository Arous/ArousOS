# ArousOS v2.5 — AI-Native Personal Engineering OS

`Spec #401e94d` `Rules: 2` `Skills: 9` `Hard Gates: 1` `Router Budget: 344/500 tok (PASS)` `Python 3.11+ Stdlib` `macOS · Ubuntu · Docker` `Agents: claude · codex · oh-my-pi · agy`

Universal 2-Tier Single Source of Truth (`~/my-engineering-os`) for **Claude Code**, **Codex**, **Oh-My-Pi**, and **Antigravity**. Built 100% on the Python 3.11+ standard library with zero external runtime dependencies, fail-open SQLite WAL event capture, isolated `/tmp` nightly curation, and zero-rot auto-synced architecture diagrams.

## Visual Architecture Gallery

All diagrams below are deterministically regenerated from disk by `bin/os-render-docs` on every commit.

### System Overview
![Architecture Overview](docs/assets/00-architecture-overview.svg)

### UML 2.5 Composite Structure (`cmp`)
![UML Composite Structure](docs/assets/01-uml-composite-structure.svg)

### UML 2.5 Activity & Swimlanes (`act`)
![UML Activity Diagram](docs/assets/02-uml-activity-swimlane.svg)

### UML 2.5 State Machine (`stm` — 90d Dedup & Doc Rot GC)
![UML State Machine](docs/assets/03-uml-state-machine.svg)

## Interactive Local HTML Dashboard

Open the 100% self-contained interactive blueprint dashboard (with live SQLite telemetry, 3-tab clickable UML 2.5 viewer, load simulator, 2-Tier code inspector, and one-click prompt copy deck):

- Local file: [docs/dashboard/index.html](docs/dashboard/index.html)
- Desktop quick launch: `os-dashboard`
- Headless Linux / Docker HTTP mode: `os-dashboard --serve --port 8787`

## Auto-Synced Repository Inventory

<!-- AUTO-INVENTORY:START -->
- **Spec Hash:** `#401e94d` (`35` source files)
- **Router Budget (`templates/AGENTS.router.md`):** `344 / 500 tok` · `0 fenced blocks` · **PASS**

### Global Rules (`global/rules/*.md`)

| Rule | File | Tokens | `delete_cond` | Summary |
| --- | --- | ---: | --- | --- |
| `global-base` | `global/rules/global-base.md` | 369 | `never` | Core rules for claude, codex, oh-my-pi, and agy. |
| `python-core` | `global/rules/python-core.md` | 1514 | `python>=3.13` | Python 3.11+ stdlib-only patterns for zero-dependency CLIs, SQLite WAL resilience, atomic writes, and fail-open hooks. |

### Control Skills (`global/skills/*/SKILL.md`)

| Skill ID | Category | Tokens | Summary |
| --- | --- | ---: | --- |
| `01-plan-gate` | `planning` | 895 | ① 설계·인터페이스 우선 승인 — Use before multi-file edits, schema/API changes, or ambiguous tasks to lock scope, public signatures, and inva… |
| `02-test-first` | `testing` | 846 | ② 구현 대신 테스트 케이스 우선 리뷰 — Use before implementing features or fixing bugs to author failing Red tests covering happy, boundary, and… |
| `03-atomic-impl` | `implementation` | 844 | ③ 200줄 이내 커밋 단위 분할 구현 — Use when writing production code to land self-contained, independently verified slices under 200 diff lin… |
| `04-impact-check` | `verification` | 881 | ④ 사이드 이펙트 요약 및 자가 검증 — Use before committing, merging, or declaring done to audit caller blast radius, Hard Gates, router token b… |
| `05-research-fact` | `research` | 927 | ⑤ 추측 금지 코드베이스 팩트 조사 — Use when diagnosing bugs, exploring unfamiliar code, or answering architecture questions strictly from file… |
| `06-walkthrough` | `comprehension` | 881 | ⑥ 멘탈 모델 복구용 실행 경로 역추적 — Use after rapid AI edits or when onboarding onto complex logic to trace end-to-end execution, state mutat… |
| `07-re0-handoff` | `handoff` | 817 | ⑦ paperthin re0-git 커밋 인계 + 브랜치 스냅샷 — Use when ending a session, switching agents, or compacting context to emit a zero-ambiguity… |
| `08-ssotize-audit` | `curation` | 942 | paperthin ssotize 중복 문서 단일화 — Use when rules, anti-patterns, or AGENTS.md accumulate duplicate prose or stale instructions that m… |
| `09-os-capture` | `capture` | 1057 | 수동 교정 시 4대 에이전트 공용 캡처 지침 — Use immediately whenever the user corrects an agent assumption, code pattern, or invariant violation t… |

### Hard Gates (`gates/detectors/*.py`)

| Detector | File | Summary |
| --- | --- | --- |
| `check_layer_boundary` | `gates/detectors/check_layer_boundary.py` | Hard Gate AST detector: block domain modules from importing infra, infrastructure, or adapters. |

### CLI Executables (`bin/*`)

| Command | Executable | Summary |
| --- | --- | --- |
| `check-router-budget` | `yes` | Validate AGENTS.md / AGENTS.router.md token budget and zero-code-block rule. |
| `install-scheduler` | `yes` | Install, inspect, or uninstall the 04:00 daily os-curate scheduler (launchd / systemd / cron). |
| `os-capture` | `yes` | Fail-open multi-agent error & learning capture CLI for Engineering OS. |
| `os-curate` | `yes` | 2-Stage Nightly Curator: 0-token SQLite/Doc-Rot Stage 1 + isolated worktree Stage 2. |
| `os-dashboard` | `yes` | Refresh live SQLite metrics and open or serve the ArousOS interactive HTML dashboard. |
| `os-init-project` | `yes` | Initialize Tier 2 project workspace with AGENTS.md router, symlinks, invariants, and hook. |
| `os-render-docs` | `yes` | Deterministically render ArousOS SVGs, HTML dashboard, README.md, and live metrics. |
| `os-review` | `yes` | Human-in-the-loop review gate for nightly curate/* branches. |
| `os-run` | `yes` | Universal command wrapper that captures non-zero failures into SQLite. |
| `os-sync-agents` | `yes` | Synchronize ArousOS CLI tools, rules, skills, hooks, and shell env across 4 agents. |
<!-- AUTO-INVENTORY:END -->

## Quickstart (macOS & Ubuntu / Docker)

### 1. Bootstrap Tier 1 SSOT (`~/my-engineering-os`)

```bash
# Clone or symlink repository to ~/my-engineering-os
cd ~/my-engineering-os

# Sync all 4 agents safely (preserves existing user rules & skills)
./bin/os-sync-agents --mode safe
source ~/.config/engineering-os/env.sh

# Install nightly 04:00 curator (launchd on macOS, systemd on Ubuntu, cron on Docker)
install-scheduler
```

### 2. Initialize Any Tier 2 Project Workspace

```bash
cd /path/to/your-project
os-init-project .
```

### 3. Open the Interactive Blueprint Dashboard

```bash
# macOS / Desktop Linux
os-dashboard

# Headless Ubuntu / Docker Container
os-dashboard --serve --port 8787
```

## CLI Cheatsheet

| Command | Purpose |
| --- | --- |
| `os-sync-agents [--mode safe\|replace]` | Symlink `~/.local/bin/*`, sync `claude`/`codex`/`oh-my-pi`/`agy`, install pre-commit hook |
| `os-init-project [dir]` | Deploy Tier 2 `AGENTS.md` (<=500 tok), `CLAUDE.md` symlink, `INVARIANTS.md`, `.envrc`, pre-commit hook |
| `os-run [--] <cmd...>` | Stream stdout/stderr in real time, preserve exit code, record failures (`rc != 0`) to `state/events.db` |
| `os-capture --hook` / `os-capture record ...` | Fail-open (`exit 0`) hook/manual capture into SQLite WAL + refresh `state/live_metrics.js` |
| `os-curate [--dry-run] [--offline]` | 2-Stage nightly curator (0-tok Stage 1 -> `/tmp` isolated worktree Stage 2 -> `curate/*` branch) |
| `os-review status\|diff\|apply\|reject` | Morning PR gate to inspect, merge (`--no-ff`), or reject nightly curation branches |
| `os-render-docs [--stage\|--check\|--live-only]` | Deterministically regenerate SVGs, dashboard HTML, `README.md`, or refresh live DB metrics |
| `os-dashboard [--serve] [--port 8787] [--no-open]` | Refresh live metrics and open/serve `docs/dashboard/index.html` |
| `check-router-budget [file]` | Verify `AGENTS.md` is <=500 tokens and contains zero fenced code blocks |
| `install-scheduler [--status\|--uninstall]` | Install/inspect OS-native 04:00 scheduler (`launchd` / `systemd` / `cron`) |
