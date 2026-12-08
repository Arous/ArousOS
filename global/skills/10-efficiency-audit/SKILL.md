---
name: 10-efficiency-audit
description: "⑩ 범용 10배 효율화 감사·실행 — Run Read-Only 4-Stream forensic audit (tokens, turns, monoliths, I/O, bundles, OS friction) on every 10 PRs or on demand, then execute approved P0-P2 tiers."
category: optimization
---

# ⑩ Efficiency Audit — 10배 효율화 감사 및 P0–P2 실행

매 10 PR 누적(`os-efficiency-check --precheck`) 또는 요청 시 **Read-Only 전수 감사 → 소유자 승인 → Worktree 구현** 순서로 진행하라.

## Phase A — Read-Only 감사 (`git status` 무변경)
1. **0-Token 패킷 선소비**: `os-efficiency-check --json` (`references/audit-packet.schema.json`)을 먼저 읽어 중복 탐색을 줄인다.
2. **모델 위임**: 대형 저장소(`fanout: "4-stream"`)는 `Gemini 4 Neon (high)` 기준 4-Stream(`/swarm` 또는 읽기 전용 워커 4개)으로 `references/prompt-pack.md` Prompt 1(세션/턴·백엔드/I/O·프론트/번들·운영/DevOps)을 동시 계측한다.
3. **승인 게이트**: 감사 중 파일 수정 0바이트를 지키고, 실측 수치 기반 `Tier P0/P1/P2` 보고서와 `Needs you` 카드(`P0만 / P0+P1 / 전체 / 30일 스킵`)를 제출한다.

## Phase B — 승인 후 구현 & 워터마크 갱신
1. 승인 Tier만 `references/prompt-pack.md` Prompt 2 규약으로 격리 Worktree에서 분할·캐시·E2E 벤치마크까지 구현한다(자동 머지 금지).
2. 완료 시 `os-efficiency-check --mark-audited <project_id>`(거절 시 `--suppress <project_id> --days 30`)를 실행한다.

## Completion Criterion (완료 기준)
- `git status --short` 무변경 보고서·실측 근거와 워터마크(`mark-audited`/`suppress`) 갱신이 완료되어야 한다.
