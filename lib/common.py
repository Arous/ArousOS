"""Shared stdlib-only core utilities for AI-Native Personal Engineering OS v2.6."""

from __future__ import annotations

from collections.abc import Mapping
import copy
import fnmatch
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
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_REPO_NAME = "my-engineering-os"
DEFAULT_WARN_TOKENS = 500
DEFAULT_HARD_TOKENS = 800
ABSOLUTE_MAX_TOKENS = 1200
ROUTER_TOKEN_LIMIT = 500
POLICY_FILE_ENV = "OS_POLICY_FILE"
TOKEN_ESTIMATOR_ID = "stdlib-bpe-proxy-v2"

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
_CALIBRATED_SCAN_RE = re.compile(
    r"([^\x00-\x7f]+)|([A-Za-z0-9_]+)|(\s+)|([^\sA-Za-z0-9_\x80-\U0010ffff]+)"
)
_TOML_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_FALSE_ENV_VALUES = frozenset({"", "0", "false", "no", "off"})

# Redaction patterns ordered from structured headers/tokens to generic values/paths.
_AUTH_HEADER_RE = re.compile(
    r"(?i)(\bAuthorization\s*:\s*(?:(?:Bearer|Basic|Token)\s+)?)"
    r"(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s'\"\\;\r\n]+)"
)
_BEARER_BASIC_RE = re.compile(
    r"(?i)\b(Bearer|Basic)[ \t]+([A-Za-z0-9._~+/=-]{4,}=*)"
)
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"
)
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:"
    r"github_pat_[A-Za-z0-9_]{4,}"
    r"|(?:ghp|gho|ghu|ghs)_[A-Za-z0-9_]{4,}"
    r"|sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{6,}"
    r"|AIza[0-9A-Za-z_-]{6,}"
    r"|xox[baprs]-[0-9A-Za-z-]{4,}"
    r"|AKIA[0-9A-Z]{16}"
    r")\b"
)
_CLI_SECRET_FLAG_RE = re.compile(
    r"(?i)(--(?:token|api-key|password|secret))(=|[ \t]+)"
    r"(?!-)(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s'\"\n]+)"
)
_ENV_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:PASSWORD|API_KEY|TOKEN|SECRET))[ \t]*=[ \t]*"
    r"(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s'\"\n]+)"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])"
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
    r"(?!:[A-Za-z0-9_.-]+/)"
)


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


def resolve_policy_path(explicit: str | Path | None = None) -> Path:
    """Resolve the host policy TOML path honoring explicit arg and $OS_POLICY_FILE."""
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser()

    env_policy = os.environ.get(POLICY_FILE_ENV, "").strip()
    if env_policy:
        return Path(env_policy).expanduser()

    return Path.home() / ".config" / "engineering-os" / "policy.toml"


def default_policy() -> dict[str, Any]:
    """Return a fresh copy of the baseline host policy configuration."""
    return {
        "capture": {
            "exclude_paths": ["~/.orca/bots/**"],
            "exclude_env_vars": ["ORCA_BOT_DAEMON=1", "SUPERSET_BOT_RUNTIME"],
            "ignore_exit_rules": [
                {
                    "project_id": "orca-bots",
                    "command_regex": r"collect-friction\.mjs.*--precheck",
                    "exit_codes": [1],
                },
                {
                    "project_id": "",
                    "command_regex": r"os-efficiency-check.*--precheck",
                    "exit_codes": [1],
                },
            ],
        },
        "efficiency_audit": {
            "enabled": True,
            "pr_threshold": 20,
            "min_changed_lines": 300,
            "min_interval_days": 7,
            "suppress_days": 30,
            "exclude_labels": [
                "efficiency-audit",
                "dependencies",
                "automated",
                "test",
                "tests",
                "docs",
                "documentation",
                "assets",
                "generated",
                "perf-followup",
            ],
            "exclude_branch_prefixes": [
                "chore/efficiency-audit-",
                "curate/",
                "dependabot/",
                "renovate/",
                "eff",
                "perf/eff",
                "fix/eff",
                "test/",
                "tests/",
                "docs/",
                "assets/",
            ],
            "exclude_title_patterns": [
                r"^\[?efficiency-audit",
                r"\b[OY]-P0-\d+",
                r"\beff\d{2,}\b",
                r"^(?:test|docs)(?:\([^)]*\))?:",
                r"\[efficiency-audit-skip\]",
            ],
            "exclude_authors": ["dependabot[bot]", "renovate[bot]"],
        },
        "budgets": {
            "defaults": {
                "warn": DEFAULT_WARN_TOKENS,
                "hard": DEFAULT_HARD_TOKENS,
                "absolute_max": ABSOLUTE_MAX_TOKENS,
            },
            "projects": {},
        },
        "projects": {},
    }


def _coerce_int(value: Any, fallback: int) -> int:
    if isinstance(value, bool):
        return fallback
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return fallback
    return fallback


def _clamp_int(value: Any, fallback: int, low: int, high: int) -> int:
    parsed = _coerce_int(value, fallback)
    if high < low:
        return low
    return max(low, min(parsed, high))


def _coerce_int_list(raw: Any) -> list[int]:
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    for item in raw:
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            out.append(item)
        elif isinstance(item, str) and item.strip().lstrip("-").isdigit():
            try:
                out.append(int(item.strip()))
            except ValueError:
                pass
    return out


def _normalize_policy(raw: dict[str, Any] | None) -> dict[str, Any]:
    policy = default_policy()
    if not isinstance(raw, dict):
        return policy

    raw_capture = raw.get("capture")
    if isinstance(raw_capture, dict):
        capture = policy["capture"]
        if isinstance(raw_capture.get("exclude_paths"), list):
            capture["exclude_paths"] = [
                str(p).strip()
                for p in raw_capture["exclude_paths"]
                if isinstance(p, str) and p.strip()
            ]
        if isinstance(raw_capture.get("exclude_env_vars"), list):
            capture["exclude_env_vars"] = [
                str(e).strip()
                for e in raw_capture["exclude_env_vars"]
                if isinstance(e, str) and e.strip()
            ]
        if isinstance(raw_capture.get("ignore_exit_rules"), list):
            rules: list[dict[str, Any]] = []
            for item in raw_capture["ignore_exit_rules"]:
                if not isinstance(item, dict):
                    continue
                pid = str(item.get("project_id", "") or "").strip()
                cmd_re = str(item.get("command_regex", "") or "")
                codes = _coerce_int_list(item.get("exit_codes", []))
                if not codes and not cmd_re:
                    continue
                rules.append(
                    {
                        "project_id": pid,
                        "command_regex": cmd_re,
                        "exit_codes": codes,
                    }
                )
            capture["ignore_exit_rules"] = rules
        for k, v in raw_capture.items():
            if k not in ("exclude_paths", "exclude_env_vars", "ignore_exit_rules"):
                capture[k] = copy.deepcopy(v)

    raw_budgets = raw.get("budgets")
    if isinstance(raw_budgets, dict):
        defaults = policy["budgets"]["defaults"]
        raw_defaults = raw_budgets.get("defaults")
        if isinstance(raw_defaults, dict):
            abs_max = _clamp_int(
                raw_defaults.get("absolute_max"),
                ABSOLUTE_MAX_TOKENS,
                1,
                ABSOLUTE_MAX_TOKENS,
            )
            hard = _clamp_int(raw_defaults.get("hard"), DEFAULT_HARD_TOKENS, 1, abs_max)
            warn = _clamp_int(raw_defaults.get("warn"), DEFAULT_WARN_TOKENS, 1, hard)
            defaults["absolute_max"] = abs_max
            defaults["hard"] = hard
            defaults["warn"] = warn
            for k, v in raw_defaults.items():
                if k not in ("warn", "hard", "absolute_max"):
                    defaults[k] = copy.deepcopy(v)

        abs_ceiling = defaults["absolute_max"]
        raw_proj_budgets = raw_budgets.get("projects")
        if isinstance(raw_proj_budgets, dict):
            proj_budgets: dict[str, dict[str, Any]] = {}
            for pid, cfg in raw_proj_budgets.items():
                if not isinstance(cfg, dict):
                    continue
                p_abs = _clamp_int(
                    cfg.get("absolute_max"),
                    abs_ceiling,
                    1,
                    abs_ceiling,
                )
                p_hard = _clamp_int(cfg.get("hard"), defaults["hard"], 1, p_abs)
                p_warn = _clamp_int(cfg.get("warn"), defaults["warn"], 1, p_hard)
                entry = copy.deepcopy(cfg)
                entry["warn"] = p_warn
                entry["hard"] = p_hard
                if "absolute_max" in cfg:
                    entry["absolute_max"] = p_abs
                proj_budgets[str(pid)] = entry
            policy["budgets"]["projects"] = proj_budgets

    raw_projects = raw.get("projects")
    if isinstance(raw_projects, dict):
        projects: dict[str, dict[str, Any]] = {}
        for pid, meta in raw_projects.items():
            if isinstance(meta, dict):
                projects[str(pid)] = copy.deepcopy(meta)
        policy["projects"] = projects

    raw_eff = raw.get("efficiency_audit")
    if isinstance(raw_eff, dict):
        eff = policy["efficiency_audit"]
        if isinstance(raw_eff.get("enabled"), bool):
            eff["enabled"] = raw_eff["enabled"]
        eff["pr_threshold"] = max(1, _coerce_int(raw_eff.get("pr_threshold"), eff["pr_threshold"]))
        eff["min_changed_lines"] = max(
            0, _coerce_int(raw_eff.get("min_changed_lines"), eff["min_changed_lines"])
        )
        eff["min_interval_days"] = max(
            0, _coerce_int(raw_eff.get("min_interval_days"), eff["min_interval_days"])
        )
        eff["suppress_days"] = max(1, _coerce_int(raw_eff.get("suppress_days"), eff["suppress_days"]))
        for list_key in (
            "exclude_labels",
            "exclude_branch_prefixes",
            "exclude_title_patterns",
            "exclude_authors",
        ):
            raw_list = raw_eff.get(list_key)
            if isinstance(raw_list, list):
                eff[list_key] = [
                    str(item).strip()
                    for item in raw_list
                    if isinstance(item, str) and item.strip()
                ]
        for k, v in raw_eff.items():
            if k not in (
                "enabled",
                "pr_threshold",
                "min_changed_lines",
                "min_interval_days",
                "suppress_days",
                "exclude_labels",
                "exclude_branch_prefixes",
                "exclude_title_patterns",
                "exclude_authors",
            ):
                eff[k] = copy.deepcopy(v)

    for k, v in raw.items():
        if k not in ("capture", "budgets", "projects", "efficiency_audit"):
            policy[k] = copy.deepcopy(v)

    return policy


def load_policy(policy_path: Path | None = None) -> dict[str, Any]:
    """Load host policy TOML with defaults and clamped absolute_max bounds."""
    resolved = resolve_policy_path(policy_path)
    if not resolved.is_file():
        return default_policy()

    try:
        raw_text = resolved.read_text(encoding="utf-8")
        parsed = tomllib.loads(raw_text)
    except (OSError, tomllib.TOMLDecodeError):
        return default_policy()

    return _normalize_policy(parsed)


def _toml_str(value: str) -> str:
    escaped: list[str] = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            escaped.append("\\\\")
        elif ch == '"':
            escaped.append('\\"')
        elif ch == "\b":
            escaped.append("\\b")
        elif ch == "\t":
            escaped.append("\\t")
        elif ch == "\n":
            escaped.append("\\n")
        elif ch == "\f":
            escaped.append("\\f")
        elif ch == "\r":
            escaped.append("\\r")
        elif code < 0x20 or code == 0x7F:
            escaped.append(f"\\u{code:04x}")
        else:
            escaped.append(ch)
    escaped.append('"')
    return "".join(escaped)


def _toml_key(key: str) -> str:
    if _TOML_BARE_KEY_RE.match(key):
        return key
    return _toml_str(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, Path):
        return _toml_str(str(value))
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, str):
        return _toml_str(value)
    if isinstance(value, (list, tuple)):
        items = [_toml_value(item) for item in value if item is not None]
        return "[" + ", ".join(items) + "]"
    if isinstance(value, Mapping):
        pairs = [
            f"{_toml_key(str(k))} = {_toml_value(v)}"
            for k, v in value.items()
            if v is not None
        ]
        return "{ " + ", ".join(pairs) + " }"
    return _toml_str(str(value))


def _is_table_array(value: Any) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) > 0
        and all(isinstance(item, Mapping) for item in value)
    )


def _emit_toml_table(
    lines: list[str],
    header_parts: list[str],
    table: Mapping[str, Any],
    preferred_order: tuple[str, ...] = (),
) -> None:
    if header_parts:
        lines.append("[" + ".".join(_toml_key(p) for p in header_parts) + "]")

    ordered_keys = [k for k in preferred_order if k in table]
    ordered_keys.extend(sorted(str(k) for k in table.keys() if k not in preferred_order))

    subtables: list[tuple[str, Mapping[str, Any]]] = []
    table_arrays: list[tuple[str, list[Mapping[str, Any]]]] = []

    for key in ordered_keys:
        val = table.get(key)
        if val is None:
            continue
        if isinstance(val, Mapping):
            subtables.append((key, val))
        elif _is_table_array(val):
            table_arrays.append((key, list(val)))
        else:
            lines.append(f"{_toml_key(key)} = {_toml_value(val)}")

    for key, arr in table_arrays:
        if lines and lines[-1] != "":
            lines.append("")
        arr_header = ".".join(_toml_key(p) for p in (*header_parts, key))
        for idx, item in enumerate(arr):
            if idx > 0:
                lines.append("")
            lines.append(f"[[{arr_header}]]")
            _emit_toml_table(lines, [], item)

    for key, sub in subtables:
        if lines and lines[-1] != "":
            lines.append("")
        _emit_toml_table(lines, [*header_parts, key], sub)


def serialize_policy_toml(data: dict[str, Any]) -> str:
    """Serialize policy dictionary into clean TOML using stdlib primitives only."""
    lines: list[str] = [
        "# ArousOS v2.6 Host-Only Policy Configuration",
        "# Managed via $OS_POLICY_FILE or ~/.config/engineering-os/policy.toml.",
        "",
    ]

    capture = data.get("capture")
    if isinstance(capture, Mapping):
        _emit_toml_table(
            lines,
            ["capture"],
            capture,
            preferred_order=("exclude_paths", "exclude_env_vars", "ignore_exit_rules"),
        )
        lines.append("")

    budgets = data.get("budgets")
    if isinstance(budgets, Mapping):
        defaults = budgets.get("defaults")
        if isinstance(defaults, Mapping):
            _emit_toml_table(
                lines,
                ["budgets", "defaults"],
                defaults,
                preferred_order=("warn", "hard", "absolute_max"),
            )
            lines.append("")

        proj_budgets = budgets.get("projects")
        if isinstance(proj_budgets, Mapping):
            if not proj_budgets:
                lines.append("[budgets.projects]")
                lines.append("")
            else:
                for pid in sorted(str(k) for k in proj_budgets.keys()):
                    cfg = proj_budgets[pid]
                    if isinstance(cfg, Mapping):
                        _emit_toml_table(
                            lines,
                            ["budgets", "projects", pid],
                            cfg,
                            preferred_order=("warn", "hard", "absolute_max"),
                        )
                        lines.append("")

        for extra_k in sorted(str(k) for k in budgets.keys() if k not in ("defaults", "projects")):
            extra_v = budgets[extra_k]
            if isinstance(extra_v, Mapping):
                _emit_toml_table(lines, ["budgets", extra_k], extra_v)
                lines.append("")

    projects = data.get("projects")
    if isinstance(projects, Mapping):
        if not projects:
            lines.append("[projects]")
            lines.append("")
        else:
            for pid in sorted(str(k) for k in projects.keys()):
                meta = projects[pid]
                if isinstance(meta, Mapping):
                    _emit_toml_table(
                        lines,
                        ["projects", pid],
                        meta,
                        preferred_order=("canonical_root", "display_name", "stack", "adopted_at"),
                    )
                    lines.append("")

    for top_k in sorted(str(k) for k in data.keys() if k not in ("capture", "budgets", "projects")):
        top_v = data[top_k]
        if top_v is None:
            continue
        if isinstance(top_v, Mapping):
            _emit_toml_table(lines, [top_k], top_v)
            lines.append("")
        else:
            lines.append(f"{_toml_key(top_k)} = {_toml_value(top_v)}")

    rendered = "\n".join(lines).rstrip() + "\n"
    tomllib.loads(rendered)
    return rendered


def save_policy_atomic(data: dict[str, Any], policy_path: Path | None = None) -> Path:
    """Atomically write policy TOML with 0700 parent directory and 0600 file mode."""
    target = resolve_policy_path(policy_path)
    rendered = serialize_policy_toml(data)
    new_bytes = rendered.encode("utf-8")

    target.parent.mkdir(parents=True, exist_ok=True)
    protected_parents = {
        Path("/tmp"),
        Path("/private/tmp"),
        Path("/var/tmp"),
        Path.home(),
    }
    if target.parent not in protected_parents:
        try:
            os.chmod(target.parent, 0o700)
        except OSError:
            pass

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

        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    return target


def resolve_project_budget(
    policy: dict[str, Any],
    project_id: str | None = None,
) -> tuple[int, int, int]:
    """Return bounded (warn_limit, hard_limit, absolute_max) for a project."""
    budgets = policy.get("budgets", {}) if isinstance(policy, dict) else {}
    defaults = budgets.get("defaults", {}) if isinstance(budgets, dict) else {}

    abs_max = _clamp_int(
        defaults.get("absolute_max") if isinstance(defaults, dict) else None,
        ABSOLUTE_MAX_TOKENS,
        1,
        ABSOLUTE_MAX_TOKENS,
    )
    default_hard = _clamp_int(
        defaults.get("hard") if isinstance(defaults, dict) else None,
        DEFAULT_HARD_TOKENS,
        1,
        abs_max,
    )
    default_warn = _clamp_int(
        defaults.get("warn") if isinstance(defaults, dict) else None,
        DEFAULT_WARN_TOKENS,
        1,
        default_hard,
    )

    if project_id and isinstance(budgets, dict):
        proj_map = budgets.get("projects", {})
        if isinstance(proj_map, dict):
            pid_clean = project_id.strip()
            cfg = proj_map.get(pid_clean)
            if not isinstance(cfg, dict):
                cfg = proj_map.get(_slugify_project_id(pid_clean))
            if isinstance(cfg, dict):
                p_abs = _clamp_int(cfg.get("absolute_max"), abs_max, 1, abs_max)
                p_hard = _clamp_int(cfg.get("hard"), default_hard, 1, p_abs)
                p_warn = _clamp_int(cfg.get("warn"), default_warn, 1, p_hard)
                return (p_warn, p_hard, p_abs)

    return (default_warn, default_hard, abs_max)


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


def _slugify_project_id(raw: str) -> str:
    val = (raw or "").strip().lower()
    if val.endswith(".git") and len(val) > 4:
        val = val[:-4]
    val = re.sub(r"[^a-z0-9._-]+", "-", val)
    val = val.strip("-._")
    return val or "unknown"


def _extract_origin_repo_slug(work_dir: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(work_dir), "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""

    if proc.returncode != 0:
        return ""
    raw_url = proc.stdout.strip().rstrip("/")
    if not raw_url:
        return ""

    tail = raw_url.rsplit("/", 1)[-1]
    if ":" in tail and "://" not in raw_url:
        tail = tail.rsplit(":", 1)[-1]
    elif ":" in raw_url and "/" not in raw_url.split(":", 1)[1]:
        tail = raw_url.rsplit(":", 1)[-1]
    return _slugify_project_id(tail) if tail else ""


def _resolve_git_branch(work_dir: Path) -> str:
    try:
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
                return (
                    f"detached-{sha.stdout.strip()}"
                    if sha.returncode == 0 and sha.stdout.strip()
                    else "HEAD"
                )
            return branch_name

        sym = subprocess.run(
            ["git", "-C", str(work_dir), "symbolic-ref", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if sym.returncode == 0 and sym.stdout.strip():
            return sym.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def resolve_project_identity(cwd: str | Path | None = None) -> dict[str, str]:
    """Resolve worktree-invariant project identity via git common dir and origin slug."""
    try:
        target = Path(cwd).expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    except OSError:
        return {
            "project_id": "unknown",
            "canonical_root": "",
            "checkout_name": "",
            "git_branch": "",
        }

    if not target.exists():
        name = target.name or "unknown"
        return {
            "project_id": _slugify_project_id(name),
            "canonical_root": str(target),
            "checkout_name": name,
            "git_branch": "",
        }

    work_dir = target if target.is_dir() else target.parent
    checkout_name = work_dir.name
    canonical_root_path = work_dir
    git_branch = ""

    try:
        top = subprocess.run(
            ["git", "-C", str(work_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        common = subprocess.run(
            ["git", "-C", str(work_dir), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if top.returncode == 0 and top.stdout.strip():
            top_path = Path(top.stdout.strip()).resolve()
            checkout_name = top_path.name or checkout_name
            canonical_root_path = top_path

        if common.returncode == 0 and common.stdout.strip():
            raw_common = Path(common.stdout.strip())
            common_path = (
                raw_common.resolve()
                if raw_common.is_absolute()
                else (work_dir / raw_common).resolve()
            )
            if common_path.name == ".git":
                canonical_root_path = common_path.parent
            elif ".git" in common_path.parts:
                idx = common_path.parts.index(".git")
                canonical_root_path = (
                    Path(*common_path.parts[:idx]) if idx > 0 else common_path.parent
                )
            else:
                canonical_root_path = common_path

            git_branch = _resolve_git_branch(work_dir)
        elif top.returncode == 0 and top.stdout.strip():
            git_branch = _resolve_git_branch(work_dir)
        else:
            return {
                "project_id": _slugify_project_id(work_dir.name),
                "canonical_root": str(work_dir),
                "checkout_name": checkout_name,
                "git_branch": "",
            }
    except (OSError, subprocess.SubprocessError):
        return {
            "project_id": _slugify_project_id(work_dir.name),
            "canonical_root": str(work_dir),
            "checkout_name": checkout_name,
            "git_branch": "",
        }

    root_name = canonical_root_path.name
    if root_name and root_name not in (".", ".git"):
        project_id = _slugify_project_id(root_name)
    else:
        origin_slug = _extract_origin_repo_slug(work_dir)
        project_id = origin_slug or _slugify_project_id(checkout_name)

    return {
        "project_id": project_id,
        "canonical_root": str(canonical_root_path),
        "checkout_name": checkout_name,
        "git_branch": git_branch,
    }


def detect_git_context(cwd: str | Path | None = None) -> tuple[str, str]:
    """Return (project_id, git_branch) safely without raising."""
    ident = resolve_project_identity(cwd)
    return (ident["project_id"], ident["git_branch"])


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


def redact_sensitive_text(text: str) -> str:
    """Mask tokens, credentials, secret flags/env vars, emails, and home paths."""
    if not text:
        return ""

    out = _AUTH_HEADER_RE.sub(r"\1[REDACTED_TOKEN]", text)
    out = _BEARER_BASIC_RE.sub(r"\1 [REDACTED_TOKEN]", out)
    out = _JWT_RE.sub("[REDACTED_TOKEN]", out)
    out = _KNOWN_TOKEN_RE.sub("[REDACTED_TOKEN]", out)
    out = _CLI_SECRET_FLAG_RE.sub(r"\1\2[REDACTED]", out)
    out = _ENV_SECRET_ASSIGN_RE.sub(r"\1=[REDACTED]", out)
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)

    home_candidates: list[str] = []
    for raw_home in (
        os.environ.get("HOME", ""),
        str(Path.home()),
    ):
        cleaned = raw_home.strip().rstrip("/")
        if cleaned and cleaned != "/":
            home_candidates.append(cleaned)
            try:
                resolved = str(Path(cleaned).resolve()).rstrip("/")
                if resolved and resolved != "/":
                    home_candidates.append(resolved)
            except OSError:
                pass

    unique_homes = sorted(set(home_candidates), key=len, reverse=True)
    for home_prefix in unique_homes:
        pattern = re.compile(re.escape(home_prefix) + r"(?=$|[/\\:\s'\"\)\],;])")
        out = pattern.sub("~", out)

    return out


def _candidate_paths(path_like: str | Path) -> list[str]:
    expanded = os.path.expanduser(str(path_like))
    abs_path = os.path.abspath(expanded)
    candidates = [Path(abs_path).as_posix()]
    try:
        real_path = Path(os.path.realpath(abs_path)).as_posix()
        if real_path not in candidates:
            candidates.append(real_path)
    except OSError:
        pass
    return candidates


def _path_matches_pattern(cwd_candidates: list[str], raw_pattern: str) -> bool:
    pat_raw = (raw_pattern or "").strip()
    if not pat_raw:
        return False

    pat_expanded = os.path.expanduser(pat_raw)
    is_tree_glob = pat_expanded.endswith("/**")
    if is_tree_glob:
        base_raw = pat_expanded[:-3].rstrip("/") or "/"
        for base in _candidate_paths(base_raw):
            prefix = base.rstrip("/")
            for cwd_str in cwd_candidates:
                if cwd_str == prefix or cwd_str.startswith(prefix + "/"):
                    return True
        return False

    for pat in _candidate_paths(pat_expanded):
        for cwd_str in cwd_candidates:
            if fnmatch.fnmatchcase(cwd_str, pat):
                return True
    return False


def should_ignore_capture(
    policy: dict[str, Any],
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    project_id: str = "",
    command: str = "",
    exit_code: int | None = None,
) -> bool:
    """Evaluate host policy exclusions (env vars, paths, and ignore_exit_rules)."""
    capture = policy.get("capture", {}) if isinstance(policy, dict) else {}
    if not isinstance(capture, dict):
        return False

    active_env = os.environ if env is None else env

    for spec in capture.get("exclude_env_vars", []):
        if not isinstance(spec, str) or not spec.strip():
            continue
        item = spec.strip()
        if "=" in item:
            key, expected = item.split("=", 1)
            if active_env.get(key.strip()) == expected:
                return True
        else:
            val = active_env.get(item)
            if val is not None and val.strip().lower() not in _FALSE_ENV_VALUES:
                return True

    target_cwd = cwd if cwd is not None else Path.cwd()
    cwd_candidates = _candidate_paths(target_cwd)
    for pat in capture.get("exclude_paths", []):
        if isinstance(pat, str) and _path_matches_pattern(cwd_candidates, pat):
            return True

    pid_norm = project_id.strip().lower()
    cmd_text = command or ""
    for rule in capture.get("ignore_exit_rules", []):
        if not isinstance(rule, dict):
            continue
        rule_pid = str(rule.get("project_id", "") or "").strip().lower()
        if rule_pid and pid_norm != rule_pid:
            continue

        rule_regex = str(rule.get("command_regex", "") or "")
        if rule_regex:
            try:
                if not re.search(rule_regex, cmd_text):
                    continue
            except re.error:
                continue

        codes = _coerce_int_list(rule.get("exit_codes", []))
        if codes:
            if exit_code is None or exit_code not in codes:
                continue
            return True

        if rule_regex and exit_code is not None:
            return True

    return False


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


def _migrate_schema_if_needed(conn: sqlite3.Connection) -> None:
    """Idempotently migrate v2.5 SQLite tables/views to v2.6 without losing rows."""
    tables = {
        str(row["name"])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    changed = False

    if "events" in tables:
        event_cols = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(events)").fetchall()
        }
        if "project_id" not in event_cols:
            conn.execute(
                "ALTER TABLE events ADD COLUMN project_id TEXT NOT NULL DEFAULT '';"
            )
            changed = True

    if "rule_registry" in tables:
        reg_cols = {
            str(row["name"])
            for row in conn.execute("PRAGMA table_info(rule_registry)").fetchall()
        }
        if "project_id" not in reg_cols:
            conn.execute(
                "ALTER TABLE rule_registry ADD COLUMN project_id TEXT NOT NULL DEFAULT '';"
            )
            changed = True
        if "scope" not in reg_cols:
            conn.execute(
                "ALTER TABLE rule_registry ADD COLUMN scope TEXT NOT NULL DEFAULT 'global';"
            )
            changed = True

    view_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'view' AND name = 'v_promotion_candidates'"
    ).fetchone()
    if view_row is not None:
        view_cols = {
            str(row["name"])
            for row in conn.execute(
                "PRAGMA table_info(v_promotion_candidates)"
            ).fetchall()
        }
        view_sql = str(view_row["sql"] or "")
        if "project_ids" not in view_cols or "NULLIF(project_id" not in view_sql:
            conn.execute("DROP VIEW IF EXISTS v_promotion_candidates;")
            changed = True

    if changed:
        conn.commit()


def connect_db(
    db_path: Path | None = None,
    repo_root: Path | None = None,
    init_schema: bool = True,
    read_only: bool = False,
) -> sqlite3.Connection | None:
    """Open SQLite connection with busy_timeout, WAL->TRUNCATE fallback, and migration."""
    resolved_db = Path(db_path).expanduser() if db_path is not None else get_db_path(repo_root)
    if read_only:
        if not resolved_db.is_file():
            return None
        wal_path = Path(f"{resolved_db}-wal")
        # SQLite WAL mode creates 0-byte -wal/-shm sidecars even with mode=ro when none exist.
        # Use immutable=1 only when no -wal sidecar exists to avoid both sidecar writes and stale reads.
        query = "mode=ro" if wal_path.exists() else "mode=ro&immutable=1"
        uri = f"{resolved_db.resolve().as_uri()}?{query}"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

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
        _migrate_schema_if_needed(conn)
        schema_path = resolve_repo_root(repo_root) / SCHEMA_SQL_REL
        schema_sql = schema_path.read_text(encoding="utf-8")
        conn.executescript(schema_sql)

    return conn


def estimate_tokens(text: str) -> int:
    """Calibrated single-pass stdlib BPE-proxy token counter."""
    if not text:
        return 0

    chunk_total = 0.0
    ascii_count = 0
    non_ascii_count = 0

    for match in _CALIBRATED_SCAN_RE.finditer(text):
        non_ascii, word, ws, sym = match.groups()
        if non_ascii is not None:
            n = len(non_ascii)
            non_ascii_count += n
            chunk_total += n * 1.1
        elif word is not None:
            n = len(word)
            ascii_count += n
            chunk_total += max(0.5, n / 4.0)
        elif ws is not None:
            ascii_count += len(ws)
        elif sym is not None:
            n = len(sym)
            ascii_count += n
            chunk_total += n * 0.35

    floor_total = ascii_count / 4.2 + non_ascii_count * 1.05
    return math.ceil(max(chunk_total, floor_total))


def validate_router_text(
    text: str,
    limit: int | None = None,
    *,
    warn_limit: int = DEFAULT_WARN_TOKENS,
    hard_limit: int = DEFAULT_HARD_TOKENS,
    absolute_max: int = ABSOLUTE_MAX_TOKENS,
    allow_unbounded: bool = False,
) -> dict[str, Any]:
    """Validate router markdown against calibrated proxy budgets and zero-fence rule."""
    effective_abs = (
        max(1, int(absolute_max))
        if allow_unbounded
        else max(1, min(int(absolute_max), ABSOLUTE_MAX_TOKENS))
    )

    requested_hard = int(limit) if limit is not None else int(hard_limit)
    if allow_unbounded:
        effective_hard = max(1, requested_hard)
        effective_abs = max(effective_abs, effective_hard)
    else:
        effective_hard = max(1, min(requested_hard, effective_abs))

    effective_warn = max(1, min(int(warn_limit), effective_hard))

    # Inline HTML budget comments are explicitly ignored so routers cannot raise their own ceiling.
    proxy_tokens = estimate_tokens(text)
    has_code_block = bool(_FENCE_RE.search(text))
    errors: list[str] = []
    warnings: list[str] = []

    if not text.strip():
        errors.append("Router text is empty.")
    if has_code_block:
        errors.append("Fenced code blocks (``` or ~~~) are forbidden in AGENTS router.")
    if proxy_tokens > effective_hard:
        errors.append(
            f"Estimated proxy_tokens ({proxy_tokens}) exceed hard limit ({effective_hard})."
        )
    elif proxy_tokens > effective_warn:
        warnings.append(
            f"Estimated proxy_tokens ({proxy_tokens}) exceed warn limit "
            f"({effective_warn}, hard={effective_hard})."
        )

    return {
        "ok": len(errors) == 0,
        "warn": len(warnings) > 0,
        "tokens": proxy_tokens,
        "proxy_tokens": proxy_tokens,
        "estimator": TOKEN_ESTIMATOR_ID,
        "limit": effective_hard,
        "warn_limit": effective_warn,
        "hard_limit": effective_hard,
        "absolute_max": effective_abs,
        "has_code_block": has_code_block,
        "errors": errors,
        "warnings": warnings,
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
        "by_project": {},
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

        event_cols = {
            str(r["name"])
            for r in conn.execute("PRAGMA table_info(events)").fetchall()
        }
        proj_expr = (
            "COALESCE(NULLIF(project_id, ''), NULLIF(project_name, ''), 'unknown')"
            if "project_id" in event_cols
            else "COALESCE(NULLIF(project_name, ''), 'unknown')"
        )
        for r in conn.execute(
            f"SELECT {proj_expr} AS proj, COUNT(*) AS cnt FROM events GROUP BY proj"
        ).fetchall():
            metrics["by_project"][str(r["proj"])] = int(r["cnt"])

        view_cols = {
            str(r["name"])
            for r in conn.execute("PRAGMA table_info(v_promotion_candidates)").fetchall()
        }
        select_cols = [
            "fingerprint",
            "max_severity",
            "distinct_hits",
            "project_spread",
        ]
        if "project_ids" in view_cols:
            select_cols.append("project_ids")
        select_cols.extend(
            [
                "agents_involved",
                "os_involved",
                "sample_summary",
                "trace_paths",
                "last_seen_at",
            ]
        )

        candidates = conn.execute(
            f"""
            SELECT {", ".join(select_cols)}
            FROM v_promotion_candidates
            ORDER BY distinct_hits DESC, last_seen_at DESC
            LIMIT 10
            """
        ).fetchall()
        cleaned_candidates: list[dict[str, Any]] = []
        for cand in candidates:
            item = dict(cand)
            item["sample_summary"] = redact_sensitive_text(str(item.get("sample_summary", "") or ""))
            item["trace_paths"] = redact_sensitive_text(str(item.get("trace_paths", "") or ""))
            cleaned_candidates.append(item)
        metrics["recent_candidates"] = cleaned_candidates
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
    timeout: float | None = 30.0,
) -> subprocess.CompletedProcess[str]:
    """Run a git command rooted at repo_root with timeout and UTF-8 replacement."""
    cmd = ["git", "-C", str(repo_root), *args]
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=check,
        )
    except subprocess.TimeoutExpired as exc:
        if check:
            raise
        return subprocess.CompletedProcess(
            cmd,
            124,
            exc.stdout or "" if isinstance(exc.stdout, str) else "",
            f"git command timed out after {timeout}s",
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
    cwd: str | Path | None = None,
    project_id: str | None = None,
    command: str = "",
    exit_code: int | None = None,
    policy_path: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> str | None:
    """Evaluate policy exclusions, redact secrets, and insert an event into events.db."""
    policy = load_policy(policy_path)
    ident = resolve_project_identity(cwd)

    if project_id is not None and project_id.strip():
        resolved_project_id = _slugify_project_id(project_id)
    elif project_name is not None and project_name.strip():
        resolved_project_id = _slugify_project_id(project_name)
    else:
        resolved_project_id = ident["project_id"]

    if should_ignore_capture(
        policy,
        cwd=cwd,
        env=env,
        project_id=resolved_project_id,
        command=command,
        exit_code=exit_code,
    ):
        return None

    resolved_root = resolve_repo_root(repo_root)
    resolved_agent = detect_agent(agent_name)
    resolved_os = detect_host_os()
    resolved_project_name = (
        project_name
        if project_name is not None
        else (ident["checkout_name"] or resolved_project_id)
    )
    resolved_branch = git_branch if git_branch is not None else ident["git_branch"]
    resolved_session = detect_session_id(session_id)

    clean_summary = redact_sensitive_text(summary).strip()[:2000]
    clean_bad = redact_sensitive_text(bad_snippet)[:4000]
    clean_good = redact_sensitive_text(good_snippet)[:4000]
    clean_trace = redact_sensitive_text(trace_path)[:500]

    resolved_fp = (
        fingerprint.strip()
        if fingerprint and fingerprint.strip()
        else normalize_fingerprint(clean_summary, error_code=error_code)
    )
    resolved_severity = severity if severity in ("normal", "invariant") else "normal"
    resolved_source = source if source in ("hook", "wrapper", "manual") else "manual"

    conn = connect_db(db_path=db_path, repo_root=resolved_root, init_schema=True)
    try:
        conn.execute(
            """
            INSERT INTO events (
                source, agent_name, host_os, project_name, project_id, git_branch,
                session_id, fingerprint, severity, error_summary,
                bad_snippet, good_snippet, trace_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                resolved_source,
                resolved_agent,
                resolved_os,
                resolved_project_name,
                resolved_project_id,
                resolved_branch,
                resolved_session,
                resolved_fp,
                resolved_severity,
                clean_summary,
                clean_bad,
                clean_good,
                clean_trace,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    if update_metrics:
        write_live_metrics(repo_root=resolved_root, db_path=db_path)

    return resolved_fp
