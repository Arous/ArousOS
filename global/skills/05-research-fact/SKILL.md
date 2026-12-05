---
name: 05-research-fact
description: "⑤ 추측 금지 코드베이스 팩트 조사 — Use when diagnosing bugs, exploring unfamiliar code, or answering architecture questions strictly from file:line and command evidence."
category: research
---

# ⑤ Research Fact — 추측 금지 코드베이스 팩트 조사

기억이나 그럴듯한 추론에 의존하지 말고 **코드베이스의 실제 `file:line` 근거와 재현 가능한 명령어 출력**만으로 질문에 답하라.

## Execution Steps
1. **Locate Authoritative Sources**: 관련 진입점, 설정 로더, 환경변수(`OS_*`), 스키마(`state/schema.sql`), 테스트 파일을 직접 열어 정의부와 실제 호출부를 추적한다.
2. **Separate Fact vs Hypothesis**: 모든 진술을 아래 두 레이블로 엄격히 분리한다.
   - `[Verified Fact]` — 실제 읽은 `상대경로:라인범위` 또는 방금 실행한 명령어 결과로 입증된 사실.
   - `[Unverified Hypothesis]` — 아직 코드나 실행으로 확인되지 않은 가설과 이를 검증할 단일 명령어.
3. **Check Runtime Overrides**: 정적 기본값뿐 아니라 환경변수, CLI 인자 우선순위, 심볼릭 링크 대상(`readlink`), 훅 설정까지 함께 대조한다.
4. **Concise Evidence Brief**: 결론(1~2문장) → 핵심 근거 표(`파일:라인 | 역할 | 확인된 동작`) → 후속 조사가 필요한 열린 질문 순으로 정리한다.

## Completion Criterion (완료 기준)
- 모든 핵심 주장에 검증 가능한 `상대경로:라인` 또는 실행 출력 근거가 연결되어 있으며, 확인되지 않은 추측이 확정 사실처럼 서술된 문장이 0개여야 한다.
