---
name: 07-re0-handoff
description: "⑦ paperthin re0-git 커밋 인계 + 브랜치 스냅샷 — Use when ending a session, switching agents, or compacting context to emit a zero-ambiguity branch handoff packet."
category: handoff
---

# ⑦ re0-git Handoff — 커밋 인계 및 브랜치 스냅샷

세션 종료, 컨텍스트 압축, 또는 다른 에이전트(`claude` ↔ `codex` ↔ `oh-my-pi` ↔ `agy`)로의 작업 인계 시 **다음 세션이 30초 안에 이어받을 수 있는 `paperthin re0-git` 인계 스냅샷**을 작성하라.

## Execution Steps
1. **Git & Worktree Snapshot**: 현재 브랜치명, `git status -sb`, 최근 커밋(`git log -n 3 --oneline`), 미커밋 변경의 의도를 정확히 기록한다.
2. **Verified State**: 이번 세션에서 `os-run` 으로 통과시킨 테스트·게이트 목록과 아직 실행하지 못한 검증 항목을 구분해 적는다.
3. **Decisions & Dead Ends**: 확정된 설계 결정과 **이미 시도했으나 기각한 접근법(이유 포함)** 을 명시해 다음 에이전트가 같은 시행착오를 반복하지 않게 한다.
4. **Next Exact Action**: 다음 세션이 첫 턴에 바로 실행해야 할 단일 명령어와 첫 편집 대상 `파일:라인`을 지정한다.

## Completion Criterion (완료 기준)
- 대화 히스토리가 전혀 없는 새 에이전트가 이 스냅샷 하나만 읽고도 중복 조사나 죽은 경로 재시도 없이 즉시 다음 슬라이스를 실행할 수 있어야 한다.
