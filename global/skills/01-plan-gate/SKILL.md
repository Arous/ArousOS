---
name: 01-plan-gate
description: "① 설계·인터페이스 우선 승인 — Use before multi-file edits, schema/API changes, or ambiguous tasks to lock scope, public signatures, and invariants before touching code."
category: planning
---

# ① Plan Gate — 설계·인터페이스 우선 승인

프로덕션 코드를 수정하기 전에 아래 5개 항목만으로 **1페이지 설계 계약(Design Contract)** 을 먼저 제시하고 승인 게이트에서 대기하라.

## Execution Steps
1. **Read Contracts First**: `INVARIANTS.md`, `AGENTS.md`, 그리고 변경 대상 모듈의 실제 파일 경로를 먼저 읽고 현재 동작을 사실 기반으로 확인한다.
2. **Scope & Non-Goals**: 수정·생성·삭제할 정확한 상대 파일 경로 목록과 이번 작업에서 건드리지 않을 영역(Out-of-Scope)을 명시한다.
3. **Signatures & Data Contracts**: 변경되는 함수/클래스 시그니처, CLI 플래그, 입출력 타입, DB 스키마 또는 상태 전이 계약을 코드 작성 전에 확정한다.
4. **Invariants & Failure Modes**: 보존해야 할 아키텍처 불변식(`domain -> infra` 금지, fail-open 훅, 원자적 쓰기 등)과 예상 예외·롤백 전략을 적는다.
5. **Verification Plan**: 구현 직후 `os-run <command>` 로 실행할 검증 명령어와 통과 조건을 정의한다.

## Completion Criterion (완료 기준)
- 위 5개 항목이 빈칸 없이 제시되었고 아직 프로덕션 파일은 0줄 수정된 상태여야 한다. 설계 승인(`Proceed` / 확정 피드백)을 받은 뒤 `02-test-first` 또는 `03-atomic-impl` 단계로 진입한다.
