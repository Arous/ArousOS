---
name: 04-impact-check
description: "④ 사이드 이펙트 요약 및 자가 검증 — Use before committing, merging, or declaring done to audit caller blast radius, Hard Gates, router token budget, and regressions."
category: verification
---

# ④ Impact Check — 사이드 이펙트 요약 및 자가 검증

작업을 완료 선언하거나 커밋하기 전에 변경된 코드의 **호출자 파급 범위(Blast Radius)** 와 모든 Hard Gate를 전수 검증하라.

## Execution Steps
1. **Diff & Caller Trace**: `git status -sb` 및 `git diff` 를 점검하고, 시그니처·반환값·부수효과가 바뀐 모든 심볼의 상위 호출자(Callers)와 하위 의존성(Callees)을 전수 확인한다.
2. **Hard Gates Execution**: 아래 검증을 `os-run` 으로 실제 실행한다.
   - 프로젝트 테스트 스위트: `os-run <project-test-cmd>`
   - 라우터 예산 게이트(`AGENTS.md` 존재 시): `os-run check-router-budget AGENTS.md`
   - 레이어 경계 게이트: `os-run python3 ~/my-engineering-os/gates/detectors/check_layer_boundary.py .`
3. **Portability & Hygiene Audit**: 하드코딩된 로컬 홈 경로, 임시 디버그 출력, 미정리 임시 파일, `.gitignore` 누락 아티팩트가 없는지 확인한다.
4. **Impact Report**: 변경 파일 요약, 영향받는 호출 경로, 실행한 검증 명령어와 실제 종료 코드, 남은 잔여 리스크(Residual Risk)를 10줄 이내로 보고한다.

## Completion Criterion (완료 기준)
- 모든 변경 심볼의 호출자 호환성이 확인되었고, 실행한 테스트 및 Hard Gate가 전부 `exit 0` 이며 임시 산출물이 0개인 상태여야 한다.
