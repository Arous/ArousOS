---
ssot_id: anti-patterns-registry
managed_by: paperthin-ssotize
updated_policy: deduplicate-by-fingerprint
---

# Engineering Anti-Patterns Registry (`ssotize` SSOT)

Canonical catalog of recurring failure modes across `claude`, `codex`, `oh-my-pi`, and `agy`. Each entry pairs a normalized fingerprint trigger with minimal `Bad` / `Good` examples and its active enforcement tier (`Soft Rule` at 2 distinct `(session_id, git_branch)` hits; `Hard Gate` at 3+ hits or `invariant` severity).

---

## AP-001: Domain Importing Infrastructure or Adapters
- **Fingerprint**: `layer_boundary:domain_imports_infra`
- **Enforcement**: `Hard Gate` -> `gates/detectors/check_layer_boundary.py`
- **Symptom**: Domain models/services directly import database drivers, HTTP clients, or CLI adapters, making unit tests require live I/O and coupling core invariants to transport details.

### Bad
```python
# domain/order_service.py
from infra.db import get_connection
from adapters.stripe_client import charge_card
```

### Good
```python
# domain/order_service.py
from typing import Protocol

class PaymentPort(Protocol):
    def charge(self, amount_cents: int) -> str: ...
```

---

## AP-002: Router Bloat & Fenced Code Blocks in `AGENTS.md`
- **Fingerprint**: `router_budget:code_block_or_token_overflow`
- **Enforcement**: `Hard Gate` -> `bin/check-router-budget`
- **Symptom**: Embedding long code snippets, SQL schemas, or changelog prose directly in `AGENTS.md` spends context tokens on every turn across all 4 agents and buries high-priority routing pointers.

### Bad
```markdown
# AGENTS.md (1,800+ tokens with inline code examples and duplicated style guides)
```

### Good
```markdown
# AGENTS.md (<= 500 tokens, zero fenced code blocks; 1-line pointers to INVARIANTS.md and ~/my-engineering-os/global/rules/)
```

---

## AP-003: Fail-Closed Telemetry Hooks or Unhandled SQLite Mount Locks
- **Fingerprint**: `operationalerror:sqlite_wal_or_hook_crash`
- **Enforcement**: `Soft Rule` -> `global/rules/python-core.md` (`connect_db` + `os-capture --hook`)
- **Symptom**: A `PostToolUse` or extension hook raises an uncaught exception (malformed stdin JSON, missing dir, or `PRAGMA journal_mode = WAL` failing on a Docker bind mount) and stalls the coding agent.

### Bad
```python
conn.execute("PRAGMA journal_mode = WAL;")  # Crashes on bind mounts lacking -shm mmap support
```

### Good
```python
try:
    conn.execute("PRAGMA journal_mode = WAL;")
except sqlite3.OperationalError:
    conn.execute("PRAGMA journal_mode = TRUNCATE;")
```

---

## AP-004: Machine-Specific Home Paths in Shared Rules & Scripts
- **Fingerprint**: `portability:hardcoded_home_path`
- **Enforcement**: `Soft Rule` -> `global/rules/global-base.md`
- **Symptom**: Committing hardcoded host home paths (`/home/<username>/...` or macOS user directories) inside rules, hooks, or generated snapshots breaks cross-OS sync between macOS laptops, Linux workstations, and Docker containers.

### Bad
```sh
python3 /home/example-user/my-engineering-os/bin/os-render-docs --check
```

### Good
```sh
python3 "$HOME/my-engineering-os/bin/os-render-docs" --check
```

---

## AP-005: Unconditional Generated Writes Causing Git Timestamp Churn
- **Fingerprint**: `doc_rot:non_idempotent_render`
- **Enforcement**: `Hard Gate` -> `bin/os-render-docs --check` + `write_atomic_if_changed`
- **Symptom**: Embedding `datetime.now()` in rendered SVGs/READMEs or rewriting identical bytes truncates files non-atomically and dirties `git status` on every pre-commit run.

### Bad
```python
Path("README.md").write_text(f"Generated at {datetime.now()}\n" + body)
```

### Good
```python
# Derive deterministic spec_hash from source file SHA-256 digests and write only when bytes change
write_atomic_if_changed(repo_root / "README.md", rendered_readme)
```

---

<!-- SSOTIZE-AUTO-ENTRIES:START -->
## Auto-Curated Anti-Patterns (`os-curate` / `ssotize`)

_Promoted 2-hit `(session_id, git_branch)` candidates are deduplicated and appended below during Stage 2 nightly curation._
<!-- SSOTIZE-AUTO-ENTRIES:END -->
