---
name: 09-os-capture
description: "수동 교정 시 4대 에이전트 공용 캡처 지침 — Use immediately whenever the user corrects an agent assumption, code pattern, or invariant violation to log it via os-capture record."
category: capture
---

# ⑨ Universal OS Capture — 4대 에이전트 수동 교정 캡처 프로토콜

사용자가 `claude`, `codex`, `oh-my-pi`, `agy` 작업 중 잘못된 가정, 반복 실수, 아키텍처/불변식 위반을 교정하면 수정만 하고 끝내지 말고 즉시 **`os-capture record` 로 이벤트 원장(`state/events.db`)에 기록**하라.

## Execution Steps
1. **Distill Root Cause**: 단발성 오타가 아닌 재발 가능한 원인(잘못된 API 가정, 누락된 예외 처리, 레이어 침범 등)을 한 문장으로 요약하고 최소 재현 `Bad` / `Good` 스니펫을 추출한다.
2. **Choose Severity**:
   - `--severity normal`: 일반 코드 품질·컨벤션·도구 사용 교정 (90일 내 서로 다른 `(session_id, git_branch)` 2회 누적 시 Soft Rule, 3회+ 누적 시 Hard Gate 승격 후보).
   - `--severity invariant`: 아키텍처 경계·데이터 무결성·보안 불변식 위반 (1회 발생 즉시 야간 큐레이션 Hard Gate 승격 후보).
3. **Record Event**: 휴대 가능한 상대 경로만 사용해 아래 명령을 실행한다(개인 비밀키·토큰·호스트 절대 홈 경로 포함 금지).
   ```sh
   os-capture record \
     --summary "<concise root-cause summary>" \
     --severity normal \
     --bad "<minimal anti-pattern snippet>" \
     --good "<canonical replacement snippet>" \
     --trace "<relative/file/path.py>"
   ```
4. **Apply & Verify Fix**: 실제 코드에 `Good` 패턴을 반영하고 `os-run` 검증으로 수정을 마무리한다.

## Completion Criterion (완료 기준)
- 교정된 코드가 `os-run` 검증을 통과했고, `os-capture record` 가 성공 실행되어 `state/events.db` 와 `state/live_metrics.js` 에 재발 방지 원장 레코드가 반영된 상태여야 한다.
