---
name: 06-walkthrough
description: "⑥ 멘탈 모델 복구용 실행 경로 역추적 — Use after rapid AI edits or when onboarding onto complex logic to trace end-to-end execution, state mutations, and failure boundaries."
category: comprehension
---

# ⑥ Execution Walkthrough — 멘탈 모델 복구용 실행 경로 역추적

빠른 AI 구현 직후 또는 복잡한 서브시스템 분석 시 엔지니어가 즉시 멘탈 모델을 복구할 수 있도록 **진입점부터 영속화·복구 지점까지 실행 흐름을 역추적**하라.

## Execution Steps
1. **End-to-End Spine**: 실제 요청/명령 1건이 통과하는 실행 척추를 순서대로 번호 매겨 추적한다 (`Entry CLI/Hook -> Input Validation -> Core/Domain Transform -> DB/FS Side Effect -> Exit/Output`).
2. **State Mutations & Locks**: 어디서 파일, SQLite 테이블, 환경 상태, git worktree가 변경되는지 정확한 `파일:라인`과 원자성·락(`flock`, `WAL`, `os.replace`) 보장 방식을 명시한다.
3. **Failure & Fallback Map**: 외부 도구 부재, 타임아웃, 권한/마운트 오류 발생 시 fail-open(`exit 0`)으로 삼키는지 혹은 에러 코드를 전파하는지 분기별로 요약한다.
4. **Top 3 Invariants to Remember**: 향후 이 코드를 수정할 사람이 절대 깨뜨리면 안 되는 핵심 불변식 3가지를 한 줄씩 요약한다.

## Completion Criterion (완료 기준)
- 읽는 사람이 별도로 파일을 뒤지지 않고도 데이터 변환 경계, 상태 변이 지점(`파일:라인`), 예외 복구 경로를 처음부터 끝까지 재구성할 수 있어야 한다.
