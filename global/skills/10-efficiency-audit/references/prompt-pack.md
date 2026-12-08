# Universal 10× AI Engineering Efficiency Prompt Pack

> ArousOS 정본(`global/skills/10-efficiency-audit/references/prompt-pack.md`). 어떤 프로젝트·스택에도 저장소명·로컬 홈 경로 하드코딩 없이 5개 변수만 치환해 사용할 수 있는 **범용 10배 효율화 감사 → P0/P1/P2 실행 프롬프트 팩**입니다.

## Variables

| Placeholder | Description | Example |
|---|---|---|
| `{{REPO_PATH}}` | 분석·개선 대상 Git 저장소 경로 | `~/work/git/my-app` |
| `{{SESSION_LOG_PATH}}` | AI 에이전트 세션 로그(`transcript*.jsonl` 등) 경로 | `<session-dir>/logs/` |
| `{{APP_OR_TOOL_NAME}}` | 사내 콘솔, 어드민, CLI, 스튜디오 등 운영 도구명 | `Admin Console` |
| `{{PRIMARY_STACK}}` | 주 기술 스택 | `FastAPI + React/Vite + TypeScript` |
| `{{DOC_OR_KB_PATH}}` | README, 설계 문서, Obsidian 등 연결 문서 경로 (선택) | `docs/architecture/` |

---

## Prompt 1 — Read-Only 4-Stream 10× Forensic Audit (`/swarm` & Single-Agent)

```text
/swarm [Read-Only 감사 전용 — 절대 코드·문서·브랜치 수정 금지]
대상 프로젝트: {{REPO_PATH}} ({{APP_OR_TOOL_NAME}} · {{PRIMARY_STACK}})
사전 패킷(선택): `os-efficiency-check --json` 출력 요약 첨부
세션 로그(선택): {{SESSION_LOG_PATH}}
연결 문서(선택): {{DOC_OR_KB_PATH}}

지금까지의 세션 로그와 전체 코드베이스를 **읽기 전용(Read-Only)**으로 전수 분석해,
비용·속도·대화 턴·운영 효율을 10배 이상 향상시키는 구체적 리팩토링·아키텍처·워크플로우 개선 보고서를 작성하세요.
※ 분석 단계에서는 git/파일/DB/외부 문서를 1바이트도 수정하지 마세요.

[Stream 1] 세션 로그 · 비용 · 대화 턴 포렌식
- 에이전트별 스텝, 도구 호출 Top-N, Input/Cache/Output 토큰, 실패율 계산
- 반복 read_file Top 10 파일·누적 읽기 바이트·재탐색 원인 규명
- 불필요한 폴링/감시 워커·중복 검증·다회차 Visual QA 재시도 손실 정량화
- 인간 대화 턴 증가 원인 분해 및 60%+ 턴 절감 해법 도출

[Stream 2] 백엔드 · CLI · 파이프라인 심볼/모듈/성능 감사
- 변수명/함수명/클래스명/DTO 키 불일치 목록표 작성
- 거대 파일(500L+), 사문화 스크립트, 이중 SSOT 식별 및 <=250L 분할 설계
- 핫패스 I/O 병목 계측(매 요청 재해싱, 동기 CLI, HTTP no-store, 순차 subprocess, Cold Worktree)

[Stream 3] 프론트엔드 모놀리스 · 중복 UI · 상태 · 번들 · 토큰 감사
- 최상위 거대 컴포넌트(500L+) LOC 점유율 및 중복 UI 패턴 추출
- 디자인 토큰(@theme vs Raw Hex), strict Union 탈출구(`| string`), URL/자산 헬퍼 중복 조사
- 초기 Mount Fetch Waterfall, 상태 드릴링, Code-Splitting/manualChunks 부재, 메모리 누수 분석

[Stream 4] {{APP_OR_TOOL_NAME}} 운영 OS & DevOps 루프 감사
- 작업 현황 2초 가시성, 선호 영속화(localStorage/서버) & 일괄/SSE 워크플로우, 피드백 리치 캡처(스크린샷+source_hint)
- Worktree 부트스트랩, 단일 통합 게이트(verify_all), data-testid 1-Shot QA, 릴리스 정산 자동화

[필수 산출물]
1. Executive Summary (4축 Before/To-Be + Mermaid 로드맵)
2. Part 1. 세션 로그 · 턴 · 비용 5대 낭비 요인
3. Part 2. 심볼/네이밍 테이블 + 모듈 분할 + I/O·번들 최적화 청사진
4. Part 3. 운영 OS 4축(현황·다음작업·피드백·DevOps) 효율화 설계
5. Part 4. 즉시 승인 로드맵: Tier P0 (3~4x) / Tier P1 (8x) / Tier P2 (15x+) — 소유자 승인 전 구현 금지
```

---

## Prompt 2 — Tier P0 + P1 + P2 Execution Prompt (After Owner Approval)

```text
/swarm 위 10× 효율화 감사 보고서의 [실행 범위: Tier P0 + P1 + P2 (또는 선택 Tier)]를 지금 실행하세요.

1. 격리 Worktree(`origin/main` 기반) + <5s worktree_bootstrap 사용
2. 상시 stall 감시 워커 금지, 파일 배타 소유권 3분할 병렬 구현
3. 100% 역호환 모듈 분할(파사드/별칭 유지) & 단일 JSON/SSOT 통합 (`ETag 304` vs staging `no-store`)
4. `React.lazy` + `manualChunks`로 초기 JS 청크 50%+ 축소, `data-testid`/`data-feedback-source` 심기, 단위 테스트 + 1-Shot 브라우저 QA 체크인
5. Before vs After 실측 벤치마크 + 브라우저 E2E 0오류 검증 후 README/문서 업데이트
6. 단일 통합 게이트 통과 → PR → CI 녹색 → 소유자 확인/머지 → 릴리스 태그/정산 (`os-efficiency-check --mark-audited` 실행)
```

---

## Prompt 3 — 10-Line Quick-Start

```text
/swarm [Read-Only 먼저] {{REPO_PATH}} 코드베이스와 최근 AI 세션 로그를 전수 분석해
(1) 토큰·중복 read_file·불필요 폴링·대화 턴 낭비,
(2) 백엔드/CLI 네이밍 불일치·God-Class·런타임 I/O/캐시 병목,
(3) 프론트 모놀리스·중복 UI·상태 waterfall·번들 크기·디자인 토큰,
(4) 운영 UI의 작업현황·다음작업·피드백 캡처·worktree/QA/릴리스 DevOps 병목을 계측하고
[Tier P0(즉시 3x) / Tier P1(구조 8x) / Tier P2(자동화 15x)] 로드맵을 제안해 주세요.
(아직 수정하지 말고, 보고서 검토 후 승인하면 worktree에서 P0→P1→P2 구현 및 Before/After 벤치마크·E2E QA까지 일괄 진행할 예정입니다.)
```
