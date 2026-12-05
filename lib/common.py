"""Shared stdlib-only core utilities for AI-Native Personal Engineering OS v2.5."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import sqlite3
import stat
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_REPO_NAME = "my-engineering-os"
ROUTER_TOKEN_LIMIT = 500
LIVE_METRICS_REL = Path("state/live_metrics.js")
EVENTS_DB_REL = Path("state/events.db")
SCHEMA_SQL_REL = Path("state/schema.sql")
VALID_AGENTS = ("claude", "codex", "oh-my-pi", "agy", "manual")
VALID_OS = ("darwin", "linux", "linux-docker")

_AGENT_ALIASES: dict[str, str] = {
    "claude": "claude",
    "claude-code": "claude",
    "codex": "codex",
    "oh-my-pi": "oh-my-pi",
    "omp": "oh-my-pi",
    "pi": "oh-my-pi",
    "agy": "agy",
    "antigravity": "agy",
    "manual": "manual",
}

_ALLOWED_JOURNAL_MODES = frozenset(
    {"WAL", "TRUNCATE", "DELETE", "PERSIST", "MEMORY", "OFF"}
)

_CODE_RE = re.compile(r"\b((?:TID|TS|[EFWB])\d+)\b")
_EXC_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception))\b")
_ISO_TS_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[t ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:z|[+-]\d{2}:?\d{2})?\b",
    re.IGNORECASE,
)
_TIME_RE = re.compile(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_TMP_PATH_RE = re.compile(r"(?:/private)?/tmp/[^\s:'\"\])]+")
_HEX_RE = re.compile(r"\b0x[0-9a-fA-F]+\b")
_LINE_WORD_RE = re.compile(r"\bline\s+\d+\b", re.IGNORECASE)
_LINE_COL_RE = re.compile(r":\d+(?::\d+)?\b")
_DQUOTE_RE = re.compile(r'"[^"\n]*"')
_SQUOTE_RE = re.compile(r"'[^'\n]*'")
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_WS_RE = re.compile(r"\s+")
_FENCE_RE = re.compile(r"(?:```|~~~)")
_TOKEN_CHUNK_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")


def resolve_repo_root(explicit: str | Path | None = None) -> Path:
    """Resolve the Engineering OS repository root with deterministic precedence."""
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser().resolve()

    env_home = os.environ.get("OS_HOME", "").strip()
    if env_home:
        candidate = Path(env_home).expanduser()
        if candidate.is_dir():
            return candidate.resolve()

    module_root = Path(__file__).resolve().parent.parent
    if (module_root / SCHEMA_SQL_REL).exists():
        return module_root

    return (Path.home() / DEFAULT_REPO_NAME).resolve()


def get_db_path(repo_root: Path | None = None) -> Path:
    """Return the SQLite events DB path honoring $OS_EVENTS_DB."""
    env_db = os.environ.get("OS_EVENTS_DB", "").strip()
    if env_db:
        return Path(env_db).expanduser()
    return resolve_repo_root(repo_root) / EVENTS_DB_REL


def detect_host_os() -> str:
    """Detect host OS as 'darwin', 'linux', or 'linux-docker'."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "darwin"

    if Path("/.dockerenv").exists():
        return "linux-docker"

    cgroup = Path("/proc/1/cgroup")
    if cgroup.is_file():
        try:
            text = cgroup.read_text(encoding="utf-8", errors="ignore").lower()
            if any(marker in text for marker in ("docker", "containerd", "kubepods")):
                return "linux-docker"
        except OSError:
            pass

    return "linux"


def _normalize_agent_name(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    return _AGENT_ALIASES.get(cleaned)


def _match_comm_to_agent(comm: str) -> str | None:
    base = Path(comm.strip()).name.lower()
    if not base:
        return None
    if "claude" in base:
        return "claude"
    if "codex" in base:
        return "codex"
    if base in ("omp", "pi", "oh-my-pi") or base.startswith(("omp-", "pi-")):
        return "oh-my-pi"
    if "antigravity" in base or base == "agy" or base.startswith("agy-"):
        return "agy"
    return None


def _detect_agent_from_ppid(max_hops: int = 6) -> str | None:
    pid = os.getppid()
    seen: set[int] = set()
    for _ in range(max_hops):
        if pid <= 1 or pid in seen:
            break
        seen.add(pid)
        try:
            proc = subprocess.run(
                ["ps", "-p", str(pid), "-o", "ppid=,comm="],
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            break
        if proc.returncode != 0:
            break
        line = proc.stdout.strip()
        if not line:
            break
        parts = line.split(None, 1)
        if len(parts) < 2:
            break
        try:
            ppid = int(parts[0])
        except ValueError:
            break
        matched = _match_comm_to_agent(parts[1])
        if matched:
            return matched
        pid = ppid
    return None


def detect_agent(explicit: str | None = None) -> str:
    """Detect calling AI agent using explicit arg, env vars, and parent process chain."""
    if explicit is not None and explicit.strip():
        normalized = _normalize_agent_name(explicit)
        return normalized if normalized is not None else "manual"

    if os.environ.get("CLAUDECODE"):
        return "claude"
    if os.environ.get("CODEX_SANDBOX") or os.environ.get("CODEX_THREAD_ID"):
        return "codex"
    if os.environ.get("OMP_SESSION_ID") or os.environ.get("PI_CODING_AGENT_DIR"):
        return "oh-my-pi"
    if os.environ.get("ANTIGRAVITY_CLI") or os.environ.get("AGY_SESSION_ID"):
        return "agy"

    ppid_match = _detect_agent_from_ppid(max_hops=6)
    if ppid_match:
        return ppid_match

    return "manual"


def detect_git_context(cwd: str | Path | None = None) -> tuple[str, str]:
    """Return (project_name, git_branch) safely without raising."""
    try:
        target = Path(cwd).expanduser().resolve() if cwd is not None else Path.cwd()
    except OSError:
        return ("", "")

    if not target.exists():
        return (target.name, "")

    work_dir = target if target.is_dir() else target.parent
    project_name = work_dir.name
    git_branch = ""

    try:
        top = subprocess.run(
            ["git", "-C", str(work_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if top.returncode == 0 and top.stdout.strip():
            project_name = Path(top.stdout.strip()).name
        else:
            return (project_name, "")

        br = subprocess.run(
            ["git", "-C", str(work_dir), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if br.returncode == 0:
            branch_name = br.stdout.strip()
            if branch_name == "HEAD":
                sha = subprocess.run(
                    ["git", "-C", str(work_dir), "rev-parse", "--short", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                    check=False,
                )
                git_branch = (
                    f"detached-{sha.stdout.strip()}"
                    if sha.returncode == 0 and sha.stdout.strip()
                    else "HEAD"
                )
            else:
                git_branch = branch_name
        else:
            sym = subprocess.run(
                ["git", "-C", str(work_dir), "symbolic-ref", "--short", "HEAD"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if sym.returncode == 0 and sym.stdout.strip():
                git_branch = sym.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass

    return (project_name, git_branch)


def detect_session_id(explicit: str | None = None) -> str:
    """Resolve current session ID from explicit arg, agent env vars, or parent PID."""
    if explicit is not None and explicit.strip():
        return explicit.strip()

    for key in (
        "OS_SESSION_ID",
        "CLAUDE_SESSION_ID",
        "CODEX_THREAD_ID",
        "OMP_SESSION_ID",
        "AGY_SESSION_ID",
    ):
        val = os.environ.get(key, "").strip()
        if val:
            return val

    return f"pid-{os.getppid()}"


def normalize_fingerprint(text: str, error_code: str | None = None) -> str:
    """Normalize dynamic error text into a stable '<code_lower>:<12hex>' fingerprint."""
    raw = text or ""

    code_lower = ""
    if error_code and error_code.strip():
        cleaned = re.sub(r"[^a-zA-Z0-9_]+", "", error_code.strip()).lower()
        if cleaned:
            code_lower = cleaned

    if not code_lower:
        m_code = _CODE_RE.search(raw)
        if m_code:
            code_lower = m_code.group(1).lower()
        else:
            m_exc = _EXC_RE.search(raw)
            if m_exc:
                code_lower = m_exc.group(1).lower()
            else:
                code_lower = "err"

    norm = raw.lower()
    norm = _ISO_TS_RE.sub("<ts>", norm)
    norm = _TIME_RE.sub("<ts>", norm)
    norm = _UUID_RE.sub("<uuid>", norm)
    norm = _TMP_PATH_RE.sub("<tmp>", norm)
    norm = _HEX_RE.sub("<hex>", norm)
    norm = _LINE_WORD_RE.sub("line <n>", norm)
    norm = _LINE_COL_RE.sub(":<n>", norm)
    norm = _DQUOTE_RE.sub("<str>", norm)
    norm = _SQUOTE_RE.sub("<str>", norm)
    norm = _NUM_RE.sub("<n>", norm)
    norm = _WS_RE.sub(" ", norm).strip()

    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
    return f"{code_lower}:{digest}"


def connect_db(
    db_path: Path | None = None,
    repo_root: Path | None = None,
    init_schema: bool = True,
) -> sqlite3.Connection:
    """Open SQLite connection with busy_timeout and WAL->TRUNCATE Docker fallback."""
    resolved_db = Path(db_path).expanduser() if db_path is not None else get_db_path(repo_root)
    resolved_db.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(resolved_db), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA synchronous = NORMAL;")

    requested_journal = os.environ.get("OS_SQLITE_JOURNAL", "").strip().upper()
    journal_mode = requested_journal if requested_journal in _ALLOWED_JOURNAL_MODES else "WAL"
    try:
        conn.execute(f"PRAGMA journal_mode = {journal_mode};")
    except sqlite3.OperationalError:
        conn.execute("PRAGMA journal_mode = TRUNCATE;")

    if init_schema:
        schema_path = resolve_repo_root(repo_root) / SCHEMA_SQL_REL
        schema_sql = schema_path.read_text(encoding="utf-8")
        conn.executescript(schema_sql)

    return conn


def estimate_tokens(text: str) -> int:
    """Conservative stdlib BPE-proxy token counter."""
    if not text:
        return 0

    count = 0
    for chunk in _TOKEN_CHUNK_RE.findall(text):
        if chunk.isascii():
            if chunk.isalnum() or "_" in chunk:
                count += max(1, math.ceil(len(chunk) / 3.8))
            else:
                count += 1
        else:
            count += max(1, math.ceil(len(chunk) * 1.25))

    return max(count, math.ceil(len(text) / 4))


def validate_router_text(text: str, limit: int = ROUTER_TOKEN_LIMIT) -> dict[str, Any]:
    """Validate router markdown against token budget and zero-code-block invariant."""
    tokens = estimate_tokens(text)
    has_code_block = bool(_FENCE_RE.search(text))
    errors: list[str] = []

    if not text.strip():
        errors.append("Router text is empty.")
    if has_code_block:
        errors.append("Fenced code blocks (``` or ~~~) are forbidden in AGENTS router.")
    if tokens > limit:
        errors.append(f"Estimated tokens ({tokens}) exceed limit ({limit}).")

    return {
        "ok": len(errors) == 0,
        "tokens": tokens,
        "limit": limit,
        "has_code_block": has_code_block,
        "errors": errors,
    }


def write_atomic_if_changed(path: Path, content: str, encoding: str = "utf-8") -> bool:
    """Atomically write content only when SHA-256 differs from existing file."""
    target = Path(path)
    new_bytes = content.encode(encoding)
    new_hash = hashlib.sha256(new_bytes).hexdigest()

    existing_mode: int | None = None
    if target.exists() and target.is_file():
        try:
            existing_bytes = target.read_bytes()
            if hashlib.sha256(existing_bytes).hexdigest() == new_hash:
                return False
            existing_mode = stat.S_IMODE(target.stat().st_mode)
        except OSError:
            pass

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(new_bytes)
            handle.flush()
            os.fsync(handle.fileno())

        os.chmod(tmp_path, existing_mode if existing_mode is not None else 0o644)
        os.replace(tmp_path, target)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    return True


def collect_live_metrics(
    repo_root: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Collect live SQLite ledger metrics with safe defaults when DB is absent."""
    metrics: dict[str, Any] = {
        "open_events": 0,
        "candidates_90d": 0,
        "active_rules_db": 0,
        "by_agent": {agent: 0 for agent in VALID_AGENTS},
        "by_os": {os_name: 0 for os_name in VALID_OS},
        "recent_candidates": [],
        "updated_at": "static-snapshot",
    }

    resolved_db = Path(db_path).expanduser() if db_path is not None else get_db_path(repo_root)
    if not resolved_db.exists():
        return metrics

    conn: sqlite3.Connection | None = None
    try:
        conn = connect_db(db_path=resolved_db, repo_root=repo_root, init_schema=False)
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM events WHERE curation_state = 'open'"
        ).fetchone()
        if row is not None:
            metrics["open_events"] = int(row["cnt"])

        row = conn.execute("SELECT COUNT(*) AS cnt FROM v_promotion_candidates").fetchone()
        if row is not None:
            metrics["candidates_90d"] = int(row["cnt"])

        row = conn.execute("SELECT COUNT(*) AS cnt FROM rule_registry").fetchone()
        if row is not None:
            metrics["active_rules_db"] = int(row["cnt"])

        for r in conn.execute(
            "SELECT agent_name, COUNT(*) AS cnt FROM events GROUP BY agent_name"
        ).fetchall():
            agent = str(r["agent_name"])
            metrics["by_agent"][agent] = int(r["cnt"])

        for r in conn.execute(
            "SELECT host_os, COUNT(*) AS cnt FROM events GROUP BY host_os"
        ).fetchall():
            host_os = str(r["host_os"])
            metrics["by_os"][host_os] = int(r["cnt"])

        candidates = conn.execute(
            """
            SELECT
                fingerprint,
                max_severity,
                distinct_hits,
                project_spread,
                agents_involved,
                os_involved,
                sample_summary,
                trace_paths,
                last_seen_at
            FROM v_promotion_candidates
            ORDER BY distinct_hits DESC, last_seen_at DESC
            LIMIT 10
            """
        ).fetchall()
        metrics["recent_candidates"] = [dict(c) for c in candidates]
        metrics["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except sqlite3.Error:
        metrics["updated_at"] = "static-snapshot"
        return metrics
    finally:
        if conn is not None:
            conn.close()

    return metrics


def write_live_metrics(
    repo_root: Path | None = None,
    db_path: Path | None = None,
) -> Path:
    """Atomically write state/live_metrics.js from the current SQLite ledger."""
    resolved_root = resolve_repo_root(repo_root)
    out_path = resolved_root / LIVE_METRICS_REL
    metrics = collect_live_metrics(repo_root=resolved_root, db_path=db_path)
    payload = json.dumps(metrics, ensure_ascii=False, indent=2)
    payload = (
        payload.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    write_atomic_if_changed(out_path, f"window.OS_LIVE_METRICS = {payload};\n")
    return out_path


def git_run(
    repo_root: Path,
    args: list[str],
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run a git command rooted at repo_root."""
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def record_event(
    *,
    source: str,
    summary: str,
    severity: str = "normal",
    bad_snippet: str = "",
    good_snippet: str = "",
    trace_path: str = "",
    agent_name: str | None = None,
    session_id: str | None = None,
    git_branch: str | None = None,
    project_name: str | None = None,
    fingerprint: str | None = None,
    error_code: str | None = None,
    repo_root: Path | None = None,
    db_path: Path | None = None,
    update_metrics: bool = True,
) -> str:
    """Insert an event into events.db and optionally refresh state/live_metrics.js."""
    resolved_root = resolve_repo_root(repo_root)
    resolved_agent = detect_agent(agent_name)
    resolved_os = detect_host_os()
    detected_project, detected_branch = detect_git_context()
    resolved_project = project_name if project_name is not None else detected_project
    resolved_branch = git_branch if git_branch is not None else detected_branch
    resolved_session = detect_session_id(session_id)
    resolved_fp = (
        fingerprint.strip()
        if fingerprint and fingerprint.strip()
        else normalize_fingerprint(summary, error_code=error_code)
    )
    resolved_severity = severity if severity in ("normal", "invariant") else "normal"
    resolved_source = source if source in ("hook", "wrapper", "manual") else "manual"

    conn = connect_db(db_path=db_path, repo_root=resolved_root, init_schema=True)
    try:
        conn.execute(
            """
            INSERT INTO events (
                source, agent_name, host_os, project_name, git_branch,
                session_id, fingerprint, severity, error_summary,
                bad_snippet, good_snippet, trace_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                resolved_source,
                resolved_agent,
                resolved_os,
                resolved_project,
                resolved_branch,
                resolved_session,
                resolved_fp,
                resolved_severity,
                summary.strip()[:2000],
                bad_snippet[:4000],
                good_snippet[:4000],
                trace_path[:500],
            ),
        )
        conn.commit()
    finally:
        conn.close()

    if update_metrics:
        write_live_metrics(repo_root=resolved_root, db_path=db_path)

    return resolved_fp
