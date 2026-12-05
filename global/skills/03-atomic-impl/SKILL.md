---
name: 03-atomic-impl
description: "③ 200줄 이내 커밋 단위 분할 구현 — Use when writing production code to land self-contained, independently verified slices under 200 diff lines."
category: implementation
---

# ③ Atomic Implementation — 200줄 이내 커밋 단위 분할 구현

승인된 설계(`01-plan-gate`)와 테스트(`02-test-first`)를 바탕으로 **diff 기준 200줄 이내의 원자적 슬라이스(Atomic Slice)** 단위로 분할해 구현하라.

## Execution Steps
1. **Slice Decomposition**: 전체 변경이 200줄을 넘을 것으로 예상되면 독립 빌드·테스트가 가능한 순서(예: 데이터 계약 → 도메인 로직 → CLI/어댑터 배선)로 슬라이스를 나눈다.
2. **Surgical Edits**: 승인된 파일 범위만 최소한으로 수정하며, 무관한 포맷팅·리네이밍·데드코드 정리를 한 슬라이스에 섞지 않는다.
3. **Preserve Boundaries**: `~/my-engineering-os/global/rules/python-core.md` 및 프로젝트 `INVARIANTS.md` 규칙을 준수하고, `domain` 레이어에 `infra`/`adapters` 의존성을 유입하지 않는다.
4. **Green Loop per Slice**: 각 슬라이스 직후 `os-run <test-cmd>` 와 `os-run python3 ~/my-engineering-os/gates/detectors/check_layer_boundary.py .` 를 실행해 Green 상태를 확인한다.

## Completion Criterion (완료 기준)
- 현재 슬라이스의 `git diff --stat` 변경량이 목표 예산(`<= 200` lines, 불가피한 생성 파일 제외) 내에 있으며, 대상 테스트와 Hard Gate가 모두 `exit 0` 으로 통과해야 한다.
