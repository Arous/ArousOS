---
name: 02-test-first
description: "② 구현 대신 테스트 케이스 우선 리뷰 — Use before implementing features or fixing bugs to author failing Red tests covering happy, boundary, and failure paths first."
category: testing
---

# ② Test First — 구현 대신 테스트 케이스 우선 리뷰

구현 코드를 작성하기 전에 **요구사항과 불변식을 검증하는 테스트 케이스(Red)** 만 먼저 작성하고 실행 결과를 보고하라.

## Execution Steps
1. **Test Matrix 설계**: 아래 3개 축으로 검증 시나리오 표를 먼저 제시한다.
   - **Happy Path**: 핵심 정상 입출력과 종료 코드(`exit 0`).
   - **Boundary / Edge**: 빈 입력, 타임아웃, 인코딩, 경로 공백, 동시성/락 경합.
   - **Failure / Invariant**: 잘못된 입력, 레이어 위반, fail-open 또는 에러 전파 계약.
2. **Write Tests Only**: 프로덕션 모듈은 수정하지 않고 테스트 파일(또는 재현 스크립트)만 작성한다.
3. **Observe Red**: `os-run <test-runner>` 로 테스트를 실행해 문법 오류가 아닌 **의도된 어설션 실패(Expected Red)** 가 발생하는지 확인한다.
4. **Review Gate**: 작성한 테스트 목록과 Red 실패 요약을 간결히 제시해 테스트 방향이 맞는지 확인받는다.

## Completion Criterion (완료 기준)
- 모든 신규/수정 동작이 최소 1개 이상의 자동화 테스트 케이스에 매핑되었고, 프로덕션 코드 변경 전 Red 실패 로그가 확인된 상태여야 한다.
