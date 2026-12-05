---
rule_id: python-core
valid_from: 2026-01-01
delete_cond: python>=3.13
referenced_paths:
  - lib/common.py
  - gates/detectors/check_layer_boundary.py
summary: Python 3.11+ stdlib-only patterns for zero-dependency CLIs, SQLite WAL resilience, atomic writes, and fail-open hooks.
---

# Python 3.11+ Stdlib-Only Core Rules

All Tier 1 scripts, hooks, AST detectors, and doc renderers inside `~/my-engineering-os` target **Python 3.11+ standard library only** (`sqlite3`, `ast`, `pathlib`, `subprocess`, `fcntl`, `hashlib`, `json`, `argparse`, `tomllib`). Never introduce third-party PyPI runtime dependencies into hot-path tooling.

## 1. SQLite Connection & Docker WAL Fallback

Always set `busy_timeout` and gracefully degrade from `WAL` to `TRUNCATE` when running on Docker bind mounts or network filesystems that reject shared-memory `-shm` files.

### Bad
```python
import sqlite3

conn = sqlite3.connect("state/events.db")
conn.execute("PRAGMA journal_mode = WAL;")  # Crashes with OperationalError on some bind mounts
```

### Good
```python
import os
import sqlite3
from pathlib import Path

def connect_resilient(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    mode = os.environ.get("OS_SQLITE_JOURNAL", "WAL")
    try:
        conn.execute(f"PRAGMA journal_mode = {mode};")
    except sqlite3.OperationalError:
        conn.execute("PRAGMA journal_mode = TRUNCATE;")
    return conn
```

## 2. Content-Addressed Atomic File Writes

Skip disk writes when SHA-256 hashes match to prevent spurious `mtime` churn and Git dirtiness, and write via same-directory temp file + `os.replace`.

### Bad
```python
from pathlib import Path

# Truncates in-place (partial read hazard) and dirties mtime even when unchanged
Path("README.md").write_text(rendered, encoding="utf-8")
```

### Good
```python
import hashlib
import os
import tempfile
from pathlib import Path

def write_atomic_if_changed(path: Path, content: str) -> bool:
    data = content.encode("utf-8")
    if path.is_file() and hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(data).digest():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return True
```

## 3. Fail-Open Telemetry vs Exact Wrapper Exit Codes

Passive hooks (`os-capture --hook`) must swallow all internal errors and exit `0`. Active command wrappers (`os-run`) must return the child command's exact exit code even if telemetry logging fails.

### Bad
```python
import json, sys

payload = json.load(sys.stdin)  # Uncaught JSONDecodeError blocks PostToolUse!
```

### Good
```python
import json, sys

def main() -> int:
    if sys.stdin.isatty():
        return 0
    raw = sys.stdin.read().strip()
    if not raw:
        return 0
    payload = json.loads(raw)
    # process payload...
    return 0

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BaseException:
        raise SystemExit(0)
```

## 4. Portable Paths & Subprocess Discipline

### Bad
```python
import subprocess

# Shell injection surface + hardcoded user home directory
subprocess.run("python3 /home/example-user/my-engineering-os/bin/os-curate", shell=True)
```

### Good
```python
import os
import subprocess
from pathlib import Path

os_home = Path(os.environ.get("OS_HOME") or (Path.home() / "my-engineering-os"))
subprocess.run(
    ["python3", str(os_home / "bin" / "os-curate"), "--dry-run"],
    check=False,
    text=True,
    encoding="utf-8",
    timeout=60,
)
```
