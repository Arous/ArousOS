---
name: 08-ssotize-audit
description: "paperthin ssotize 중복 문서 단일화 — Use when rules, anti-patterns, or AGENTS.md accumulate duplicate prose or stale instructions that must be consolidated into one SSOT."
category: curation
---

# ⑧ ssotize Audit — 중복 문서 단일화 및 Doc Rot 정리

`paperthin ssotize` 원칙에 따라 Tier 1(`~/my-engineering-os`)과 Tier 2 프로젝트 문서 사이의 **중복 서술(Duplication)과 노후 규칙(Doc Rot)** 을 단일 정본(SSOT)으로 통합하라.

## Execution Steps
1. **Inventory & Overlap Scan**: `AGENTS.md`, `INVARIANTS.md`, `~/my-engineering-os/global/rules/*.md`, `~/my-engineering-os/knowledge/anti-patterns.md` 를 대조해 동일한 규칙이 두 곳 이상에 풀어 써진 항목을 찾는다.
2. **Doc Rot Check**: 각 규칙의 `delete_cond:`, `valid_until:`, `referenced_paths:` 메타데이터를 현재 런타임 버전(`pyproject.toml`, `package.json`, 실제 파일 존재 여부)과 대조해 수명이 끝난 항목을 식별한다.
3. **Canonical Merge**: 상세 규칙과 Bad/Good 예시는 정본 파일 한 곳(`global/rules/` 또는 `knowledge/anti-patterns.md`)에만 남기고, 상위 라우터(`AGENTS.md`)에는 1줄 컨텍스트 포인터만 남긴다.
4. **Verify Zero-Rot Gates**: 정리 후 아래 두 검증을 실행한다.
   - `os-run check-router-budget AGENTS.md` (코드블록 0개 및 `<= 500` 토큰 확인)
   - Tier 1 저장소 수정 시: `os-run ~/my-engineering-os/bin/os-render-docs --check` (또는 `--stage` 로 파생 문서 동기화)

## Completion Criterion (완료 기준)
- 각 규칙의 본문이 단일 정본 파일 1곳에만 존재하고, 만료된 `delete_cond` 규칙이 제거되었으며, `check-router-budget` 과 `os-render-docs --check` 가 모두 `exit 0` 이어야 한다.
