"""Repository scanner and deterministic doc/SVG/dashboard renderer for ArousOS v2.6.

100% Python 3.11+ standard library only. Produces deterministic, zero-external-URL
SVG 1.1 blueprints, a self-contained HTML5 interactive dashboard, and README.md.
"""

from __future__ import annotations

import ast
import hashlib
import html
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from lib.common import (
    estimate_tokens,
    git_run,
    validate_router_text,
)

REPO_DISPLAY_ROOT = "~/my-engineering-os"
OS_VERSION = "2.6"

DEFAULT_ROUTER_WARN_LIMIT = 500
DEFAULT_ROUTER_HARD_LIMIT = 800
DEFAULT_ROUTER_ABSOLUTE_MAX = 1200
DEFAULT_TOKEN_ESTIMATOR = "stdlib-bpe-proxy-v2"

SANS_FONT = "Inter, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
MONO_FONT = "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, monospace"

# Excluded generated / ephemeral paths when computing deterministic spec_hash.
_GENERATED_EXACT = {
    "README.md",
    "docs/dashboard/index.html",
    "state/live_metrics.js",
}
_CANONICAL_TOP_DIRS = frozenset({
    "adapters",
    "bin",
    "blueprints",
    "gates",
    "global",
    "knowledge",
    "lib",
    "templates",
    "tests",
})
_CANONICAL_EXACT_FILES = frozenset({
    ".gitignore",
    "state/schema.sql",
})
_IGNORED_DIR_NAMES = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
_IGNORED_FILE_NAMES = {".DS_Store", ".envrc.local"}
_IGNORED_SUFFIXES = (".pyc", ".pyo", ".bak")

_KEY_INSPECTOR_FILES: tuple[tuple[str, str, str], ...] = (
    ("templates/AGENTS.router.md", "tier2", "Tier 2 Templates"),
    ("templates/INVARIANTS.template.md", "tier2", "Tier 2 Templates"),
    ("templates/env.sh.template", "tier2", "Tier 2 Templates"),
    ("templates/envrc.template", "tier2", "Tier 2 Templates"),
    ("templates/policy.toml.template", "tier1", "Host Policy & Config"),
    ("global/rules/index.md", "tier1", "Global Rules"),
    ("state/schema.sql", "tier1", "SQLite WAL State"),
    ("lib/common.py", "tier1", "Core Stdlib Runtime"),
    ("lib/arch_spec.py", "tier1", "Core Stdlib Runtime"),
    ("bin/os-capture", "tier1", "CLI Binaries"),
    ("bin/os-run", "tier1", "CLI Binaries"),
    ("bin/os-curate", "tier1", "CLI Binaries"),
    ("bin/os-render-docs", "tier1", "CLI Binaries"),
    ("bin/os-sync-agents", "tier1", "CLI Binaries"),
    ("bin/os-init-project", "tier1", "CLI Binaries"),
    ("bin/os-efficiency-check", "tier1", "CLI Binaries"),
    ("bin/os-review", "tier1", "CLI Binaries"),
    ("bin/os-dashboard", "tier1", "CLI Binaries"),
    ("bin/check-router-budget", "tier1", "CLI Binaries"),
    ("bin/install-scheduler", "tier1", "CLI Binaries"),
    ("gates/detectors/check_layer_boundary.py", "tier1", "Hard Gates (AST)"),
    ("gates/proposals/README.md", "tier1", "Gate Proposals"),
    ("adapters/oh-my-pi/os-capture-ext.ts", "tier1", "Agent Adapters"),
    ("knowledge/anti-patterns.md", "tier1", "Knowledge & ADRs"),
    ("knowledge/adr-index.md", "tier1", "Knowledge & ADRs"),
    ("blueprints/README.md", "tier1", "Blueprints"),
)


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _relposix(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Parse lightweight YAML-like frontmatter without third-party dependencies."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end_idx = -1
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx == -1:
        return {}, text

    meta: dict[str, str] = {}
    for raw in lines[1:end_idx]:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        k = key.strip()
        v = val.strip()
        if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
            v = v[1:-1]
        if k:
            meta[k] = v
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return meta, body


def _truncate(text: str, max_len: int = 120) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def _extract_markdown_summary(body: str, meta: dict[str, str]) -> str:
    for key in ("description", "summary", "title"):
        if meta.get(key):
            return _truncate(meta[key], 130)
    heading = ""
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("<!--") or s.startswith("---") or s.startswith("```"):
            continue
        if s.startswith("#"):
            if not heading:
                heading = s.lstrip("#").strip()
            continue
        cleaned = re.sub(r"^[-*+]\s+", "", s)
        cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
        cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
        if cleaned:
            return _truncate(cleaned, 130)
    return _truncate(heading, 130) if heading else "Markdown document"


def _extract_delete_cond(text: str, meta: dict[str, str]) -> str:
    if meta.get("delete_cond"):
        return meta["delete_cond"].strip()
    for line in text.splitlines():
        m = re.match(
            r"^\s*(?:[-*]\s*)?(?:\*\*|`)?delete_cond(?:\*\*|`)?\s*:\s*`?([^`\n]+?)`?\s*$",
            line,
            flags=re.IGNORECASE,
        )
        if m:
            return m.group(1).strip()
    inline = re.search(r"delete_cond\s*[:=]\s*([^\s,;)`|]+)", text, flags=re.IGNORECASE)
    if inline:
        return inline.group(1).strip()
    return ""


def _extract_python_docstring(text: str) -> str:
    try:
        tree = ast.parse(text)
        doc = ast.get_docstring(tree)
        if doc:
            for line in doc.splitlines():
                if line.strip():
                    return _truncate(line.strip(), 120)
    except SyntaxError:
        pass
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#!"):
            continue
        if s.startswith("#"):
            comment = s.lstrip("#").strip()
            if comment and not comment.startswith(("coding:", "-*-")):
                return _truncate(comment, 120)
        else:
            break
    return ""


def _extract_script_summary(path: Path, text: str) -> str:
    if path.suffix in ("", ".py") or text.startswith("#!/usr/bin/env python"):
        doc = _extract_python_docstring(text)
        if doc:
            return doc
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#!"):
            continue
        if s.startswith(("//", "#", "/*", "*")):
            cleaned = s.lstrip("/*# ").rstrip("*/ ").strip()
            if cleaned:
                return _truncate(cleaned, 120)
        else:
            break
    if path.suffix == ".toml" or path.name.endswith(".toml.template"):
        return "Host policy TOML template (capture exclusions, router bounds, adopted projects)"
    return f"{path.name} source file"


def _infer_lang(relpath: str, text: str) -> str:
    suffix = Path(relpath).suffix.lower()
    if suffix == ".py" or text.startswith("#!/usr/bin/env python"):
        return "python"
    if suffix == ".sql":
        return "sql"
    if suffix in (".ts", ".tsx", ".js"):
        return "typescript"
    if suffix in (".md", ".markdown"):
        return "markdown"
    if suffix == ".toml" or relpath.endswith(".toml.template"):
        return "toml"
    if suffix in (".sh", ".zsh", ".bash") or "env.sh" in relpath or "envrc" in relpath:
        return "shell"
    return "text"


def _infer_skill_category(skill_id: str) -> str:
    mapping = {
        "01-plan-gate": "planning",
        "02-test-first": "testing",
        "03-atomic-impl": "implementation",
        "04-impact-check": "verification",
        "05-research-fact": "research",
        "06-walkthrough": "comprehension",
        "07-re0-handoff": "handoff",
        "08-ssotize-audit": "curation",
        "09-os-capture": "capture",
        "10-efficiency-audit": "optimization",
    }
    return mapping.get(skill_id, "workflow")


def _is_excluded_for_hash(relpath: str) -> bool:
    parts = Path(relpath).parts
    if any(p in _IGNORED_DIR_NAMES for p in parts):
        return True
    name = parts[-1] if parts else ""
    if name in _IGNORED_FILE_NAMES or name.endswith(_IGNORED_SUFFIXES):
        return True
    if relpath in _GENERATED_EXACT:
        return True
    if relpath.startswith("docs/assets/") and relpath.endswith(".svg"):
        return True
    if relpath.startswith("state/") and ".db" in name:
        return True
    return False


def _is_canonical_source(relpath: str) -> bool:
    if relpath in _CANONICAL_EXACT_FILES:
        return True
    parts = Path(relpath).parts
    return bool(parts) and parts[0] in _CANONICAL_TOP_DIRS


def _git_cached_files(repo_root: Path) -> set[str] | None:
    """Return tracked/staged relpaths from git index, or None if unavailable/empty."""
    res = git_run(repo_root, ["ls-files", "--cached", "-z"], check=False)
    if res.returncode != 0 or not res.stdout:
        return None
    items = {p for p in res.stdout.split("\x00") if p}
    return items or None


def _load_git_index_entries(repo_root: Path) -> dict[str, tuple[bytes, bool]]:
    """Read staged regular-file blobs directly from the active git index.

    Uses `git ls-files --stage -z` + `git cat-file --batch` (honoring GIT_INDEX_FILE).
    Distinguishes git failures (raises RuntimeError) from an empty index (returns {}).
    Never reads working-tree bytes.
    """
    res = git_run(repo_root, ["ls-files", "--stage", "-z"], check=False)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        raise RuntimeError(f"git ls-files --stage failed: {err}")

    stage_priority = {"0": 0, "2": 1, "3": 2, "1": 3}
    selected: dict[str, tuple[int, str, str]] = {}
    for record in res.stdout.split("\x00"):
        if not record or "\t" not in record:
            continue
        meta_part, rel = record.split("\t", 1)
        parts = meta_part.split()
        if len(parts) < 3:
            continue
        mode, sha, stage = parts[0], parts[1], parts[2]
        if mode not in ("100644", "100755"):
            continue
        if _is_excluded_for_hash(rel):
            continue
        prio = stage_priority.get(stage, 99)
        prev = selected.get(rel)
        if prev is None or prio < prev[0]:
            selected[rel] = (prio, mode, sha)

    if not selected:
        return {}

    ordered = sorted(selected.items(), key=lambda item: item[0])
    batch_input = "".join(f"{sha}\n" for _rel, (_prio, _mode, sha) in ordered).encode("ascii")
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "cat-file", "--batch"],
        input=batch_input,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git cat-file --batch failed: {err}")

    buf = proc.stdout
    pos = 0
    entries: dict[str, tuple[bytes, bool]] = {}
    for rel, (_prio, mode, sha) in ordered:
        nl = buf.find(b"\n", pos)
        if nl == -1:
            raise RuntimeError(f"Truncated git cat-file --batch header for {rel}")
        header = buf[pos:nl].decode("utf-8", errors="replace")
        pos = nl + 1
        hparts = header.split()
        if len(hparts) >= 2 and hparts[1] == "missing":
            raise RuntimeError(f"Missing git index blob {sha} for {rel}")
        if len(hparts) < 3:
            raise RuntimeError(f"Malformed git cat-file --batch header for {rel}: {header!r}")
        size = int(hparts[2])
        blob = buf[pos : pos + size]
        if len(blob) != size:
            raise RuntimeError(f"Truncated git blob for {rel}: expected {size}, got {len(blob)}")
        pos += size
        if pos < len(buf) and buf[pos : pos + 1] == b"\n":
            pos += 1
        entries[rel] = (blob, mode == "100755")
    return entries


def _load_worktree_entries(repo_root: Path) -> dict[str, tuple[bytes, bool]]:
    """Read canonical working-tree source files (plus any other tracked files)."""
    extra_tracked = _git_cached_files(repo_root)
    entries: dict[str, tuple[bytes, bool]] = {}
    for path in sorted(repo_root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = _relposix(repo_root, path)
        if _is_excluded_for_hash(rel):
            continue
        if not _is_canonical_source(rel) and (not extra_tracked or rel not in extra_tracked):
            continue
        entries[rel] = (path.read_bytes(), bool(path.stat().st_mode & 0o111))
    if extra_tracked:
        for rel in sorted(extra_tracked):
            if rel in entries or _is_excluded_for_hash(rel):
                continue
            path = repo_root / rel
            if path.is_symlink() or not path.is_file():
                continue
            entries[rel] = (path.read_bytes(), bool(path.stat().st_mode & 0o111))
    return entries


def _hash_entries(entries: dict[str, tuple[bytes, bool]]) -> tuple[str, int]:
    hasher = hashlib.sha256()
    for rel in sorted(entries):
        raw_bytes, _exe = entries[rel]
        digest = hashlib.sha256(raw_bytes).hexdigest()
        hasher.update(f"{rel}:{digest}\n".encode("utf-8"))
    return hasher.hexdigest(), len(entries)


def _count_markdown_table_entries(text: str) -> int:
    count = 0
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|") or not s.endswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not cells:
            continue
        first = cells[0].lower()
        if first in ("rule id", "rule_id") or all(
            set(c) <= {"-", ":", " "} for c in cells if c
        ):
            continue
        if all(c in ("", "—", "-") for c in cells) or first in ("—", "-"):
            continue
        count += 1
    return count


def _validate_router_calibrated(text: str) -> dict[str, Any]:
    """Validate router markdown and expose calibrated v2.6 proxy budget fields."""
    raw = validate_router_text(text)
    proxy_tokens = int(raw.get("proxy_tokens", raw.get("tokens", estimate_tokens(text))))
    has_code_block = bool(raw.get("has_code_block", False))
    warn_limit = int(raw.get("warn_limit", DEFAULT_ROUTER_WARN_LIMIT))
    if "hard_limit" in raw:
        hard_limit = int(raw["hard_limit"])
        absolute_max = int(raw.get("absolute_max", DEFAULT_ROUTER_ABSOLUTE_MAX))
        estimator = str(raw.get("estimator", DEFAULT_TOKEN_ESTIMATOR))
        errors = list(raw.get("errors", []))
        warnings = list(raw.get("warnings", []))
        warn = bool(raw.get("warn", warn_limit < proxy_tokens <= hard_limit))
        ok = bool(raw.get("ok", not errors))
    else:
        # Graceful fallback when running against legacy v2.5 validate_router_text() during parallel edits.
        hard_limit = DEFAULT_ROUTER_HARD_LIMIT
        absolute_max = DEFAULT_ROUTER_ABSOLUTE_MAX
        estimator = DEFAULT_TOKEN_ESTIMATOR
        errors = []
        warnings = []
        if not text.strip():
            errors.append("Router text is empty.")
        if has_code_block:
            errors.append("Fenced code blocks (``` or ~~~) are forbidden in AGENTS router.")
        if proxy_tokens > hard_limit:
            errors.append(
                f"Estimated proxy tokens ({proxy_tokens}) exceed hard limit ({hard_limit})."
            )
        warn = warn_limit < proxy_tokens <= hard_limit
        if warn:
            warnings.append(
                f"Estimated proxy tokens ({proxy_tokens}) exceed warn threshold ({warn_limit}); "
                f"hard limit is {hard_limit}."
            )
        ok = len(errors) == 0

    return {
        "ok": ok,
        "warn": warn,
        "tokens": proxy_tokens,
        "proxy_tokens": proxy_tokens,
        "limit": hard_limit,
        "warn_limit": warn_limit,
        "hard_limit": hard_limit,
        "absolute_max": absolute_max,
        "estimator": estimator,
        "has_code_block": has_code_block,
        "errors": errors,
        "warnings": warnings,
    }


def scan_repository(repo_root: Path, *, staged_only: bool | None = None) -> dict[str, Any]:
    """Scan repository source files and produce a deterministic inventory.

    When running inside a git commit (GIT_INDEX_FILE set) or with staged_only=True,
    reads staged file blobs directly from the active git index (`git ls-files --stage`
    + `git cat-file --batch`) so unstaged edits, unstaged deletions, and untracked files
    cannot leak into generated docs. Empty indexes stay empty (never falling back to
    working-tree scans), and git index errors raise RuntimeError.
    """
    root = Path(repo_root).resolve()
    use_staged = bool(os.environ.get("GIT_INDEX_FILE")) if staged_only is None else bool(staged_only)
    entries = _load_git_index_entries(root) if use_staged else _load_worktree_entries(root)
    sorted_rels = sorted(entries)

    def _text(rel: str) -> str:
        return entries[rel][0].decode("utf-8", errors="replace")

    # 1. Global rules (global/rules/*.md excluding compiled index.md)
    rules: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if (
            len(p.parts) != 3
            or p.parts[0] != "global"
            or p.parts[1] != "rules"
            or p.suffix != ".md"
            or p.name == "index.md"
        ):
            continue
        text = _text(rel)
        meta, body = _parse_frontmatter(text)
        rules.append(
            {
                "id": meta.get("rule_id") or p.stem,
                "name": p.name,
                "stem": p.stem,
                "relpath": rel,
                "scope": meta.get("scope", "global"),
                "stack": meta.get("stack", ""),
                "tokens": estimate_tokens(text),
                "summary": _extract_markdown_summary(body, meta),
                "valid_from": meta.get("valid_from", ""),
                "delete_cond": _extract_delete_cond(text, meta),
            }
        )

    # 1b. Compiled rule index (global/rules/index.md)
    rules_index_rel = "global/rules/index.md"
    if rules_index_rel in entries:
        idx_text = _text(rules_index_rel)
        idx_meta, idx_body = _parse_frontmatter(idx_text)
        m_auto = re.search(
            r"<!--\s*AUTO-RULES-INDEX:START\s*-->(.*?)<!--\s*AUTO-RULES-INDEX:END\s*-->",
            idx_text,
            flags=re.DOTALL,
        )
        rules_index_info: dict[str, Any] = {
            "exists": True,
            "relpath": rules_index_rel,
            "tokens": estimate_tokens(idx_text),
            "proxy_tokens": estimate_tokens(idx_text),
            "entry_count": _count_markdown_table_entries(idx_text),
            "auto_entry_count": _count_markdown_table_entries(m_auto.group(1)) if m_auto else 0,
            "summary": _extract_markdown_summary(idx_body, idx_meta),
        }
    else:
        rules_index_info = {
            "exists": False,
            "relpath": rules_index_rel,
            "tokens": 0,
            "proxy_tokens": 0,
            "entry_count": 0,
            "auto_entry_count": 0,
            "summary": "global/rules/index.md not found",
        }

    # 2. Global skills (global/skills/*/SKILL.md)
    skills: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if len(p.parts) != 4 or p.parts[0] != "global" or p.parts[1] != "skills" or p.name != "SKILL.md":
            continue
        text = _text(rel)
        meta, body = _parse_frontmatter(text)
        skill_id = p.parts[2]
        skills.append(
            {
                "id": skill_id,
                "name": meta.get("name") or skill_id,
                "category": meta.get("category") or _infer_skill_category(skill_id),
                "description": _extract_markdown_summary(body, meta),
                "relpath": rel,
                "body": body.strip(),
                "tokens": estimate_tokens(text),
            }
        )

    # 3. Hard gate detectors (gates/detectors/*.py)
    gates: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if (
            len(p.parts) != 3
            or p.parts[0] != "gates"
            or p.parts[1] != "detectors"
            or p.suffix != ".py"
            or p.name == "__init__.py"
        ):
            continue
        text = _text(rel)
        gates.append(
            {
                "name": p.name,
                "stem": p.stem,
                "relpath": rel,
                "summary": _extract_python_docstring(text) or "Hard Gate AST detector",
            }
        )

    # 3b. Non-Python Hard Gate proposals (gates/proposals/*.md)
    proposals: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if (
            len(p.parts) != 3
            or p.parts[0] != "gates"
            or p.parts[1] != "proposals"
            or p.suffix != ".md"
            or p.name.startswith(".")
        ):
            continue
        text = _text(rel)
        meta, body = _parse_frontmatter(text)
        kind = "guide" if p.name.upper() == "README.MD" else "proposal"
        proposals.append(
            {
                "id": meta.get("proposal_id") or meta.get("rule_id") or p.stem,
                "name": p.name,
                "stem": p.stem,
                "kind": kind,
                "relpath": rel,
                "project_id": meta.get("project_id", ""),
                "scope": meta.get("scope", ""),
                "stack": meta.get("stack", ""),
                "status": meta.get("status", ""),
                "tokens": estimate_tokens(text),
                "summary": _extract_markdown_summary(body, meta),
            }
        )

    # 4. CLI executables in bin/
    bins: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if len(p.parts) != 2 or p.parts[0] != "bin" or p.name.startswith(".") or p.suffix in _IGNORED_SUFFIXES:
            continue
        text = _text(rel)
        _raw, is_exe = entries[rel]
        bins.append(
            {
                "name": p.name,
                "relpath": rel,
                "executable": is_exe,
                "summary": _extract_script_summary(p, text),
            }
        )

    # 5. Adapters (adapters/**/*)
    adapters: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if len(p.parts) < 2 or p.parts[0] != "adapters" or p.name.startswith("."):
            continue
        text = _text(rel)
        adapters.append(
            {
                "name": p.name,
                "relpath": rel,
                "summary": _extract_script_summary(p, text),
            }
        )

    # 6. Templates (templates/*)
    templates: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if len(p.parts) != 2 or p.parts[0] != "templates" or p.name.startswith("."):
            continue
        text = _text(rel)
        meta, body = _parse_frontmatter(text)
        templates.append(
            {
                "name": p.name,
                "relpath": rel,
                "tokens": estimate_tokens(text),
                "summary": _extract_markdown_summary(body, meta)
                if p.suffix == ".md"
                else _extract_script_summary(p, text),
            }
        )

    # 7. state/schema.sql
    schema_exists = "state/schema.sql" in entries
    schema_info: dict[str, Any] = {
        "relpath": "state/schema.sql",
        "exists": schema_exists,
        "tables": [],
        "views": [],
    }
    if schema_exists:
        schema_sql = _text("state/schema.sql")
        schema_info["tables"] = re.findall(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z0-9_]+)",
            schema_sql,
            flags=re.IGNORECASE,
        )
        schema_info["views"] = re.findall(
            r"CREATE\s+VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z0-9_]+)",
            schema_sql,
            flags=re.IGNORECASE,
        )

    # 8. Knowledge, blueprints, lib, tests
    knowledge: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if len(p.parts) != 2 or p.parts[0] != "knowledge" or p.name.startswith("."):
            continue
        text = _text(rel)
        meta, body = _parse_frontmatter(text)
        knowledge.append(
            {
                "name": p.name,
                "relpath": rel,
                "tokens": estimate_tokens(text),
                "summary": _extract_markdown_summary(body, meta),
            }
        )

    blueprints: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if len(p.parts) != 2 or p.parts[0] != "blueprints" or p.name.startswith("."):
            continue
        text = _text(rel)
        meta, body = _parse_frontmatter(text)
        blueprints.append(
            {
                "name": p.name,
                "relpath": rel,
                "tokens": estimate_tokens(text),
                "summary": _extract_markdown_summary(body, meta),
            }
        )

    libs: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if len(p.parts) != 2 or p.parts[0] != "lib" or p.suffix != ".py":
            continue
        text = _text(rel)
        libs.append(
            {
                "name": p.name,
                "relpath": rel,
                "summary": _extract_python_docstring(text) or f"{p.name} module",
            }
        )

    tests_list: list[dict[str, Any]] = []
    for rel in sorted_rels:
        p = Path(rel)
        if (
            len(p.parts) < 2
            or p.parts[0] != "tests"
            or p.suffix != ".py"
            or p.name == "__init__.py"
            or p.name.startswith(".")
        ):
            continue
        text = _text(rel)
        tests_list.append(
            {
                "name": p.name,
                "stem": p.stem,
                "relpath": rel,
                "lines": len(text.splitlines()),
                "tokens": estimate_tokens(text),
                "summary": _extract_python_docstring(text) or f"{p.name} unit tests",
            }
        )

    # 9. Validate templates/AGENTS.router.md
    if "templates/AGENTS.router.md" in entries:
        router_check = _validate_router_calibrated(_text("templates/AGENTS.router.md"))
    else:
        router_check = {
            "ok": False,
            "warn": False,
            "tokens": 0,
            "proxy_tokens": 0,
            "limit": DEFAULT_ROUTER_HARD_LIMIT,
            "warn_limit": DEFAULT_ROUTER_WARN_LIMIT,
            "hard_limit": DEFAULT_ROUTER_HARD_LIMIT,
            "absolute_max": DEFAULT_ROUTER_ABSOLUTE_MAX,
            "estimator": DEFAULT_TOKEN_ESTIMATOR,
            "has_code_block": False,
            "errors": ["templates/AGENTS.router.md not found"],
            "warnings": [],
        }

    # 10. Deterministic spec_hash
    spec_hash, source_file_count = _hash_entries(entries)
    spec_hash7 = spec_hash[:7]

    # 11. Real-source files map for Dashboard 2-Tier File Tree & Code Inspector
    files_map: dict[str, dict[str, Any]] = {}

    def _add_inspector_file(rel: str, tier: str, group: str) -> None:
        if rel not in entries or rel in files_map:
            return
        content = _text(rel)
        files_map[rel] = {
            "relpath": rel,
            "display_path": f"{REPO_DISPLAY_ROOT}/{rel}" if tier == "tier1" else f"<project>/{rel}",
            "tier": tier,
            "group": group,
            "lang": _infer_lang(rel, content),
            "lines": len(content.splitlines()),
            "tokens": estimate_tokens(content),
            "content": content,
        }

    for rel, tier, group in _KEY_INSPECTOR_FILES:
        _add_inspector_file(rel, tier, group)
    for item in rules:
        _add_inspector_file(item["relpath"], "tier1", "Global Rules")
    if rules_index_info["exists"]:
        _add_inspector_file(rules_index_rel, "tier1", "Global Rules")
    for item in gates:
        _add_inspector_file(item["relpath"], "tier1", "Hard Gates (AST)")
    for item in proposals:
        _add_inspector_file(item["relpath"], "tier1", "Gate Proposals")
    for item in adapters:
        _add_inspector_file(item["relpath"], "tier1", "Agent Adapters")
    for item in skills:
        _add_inspector_file(item["relpath"], "tier1", "Control Skills")
    for item in tests_list:
        _add_inspector_file(item["relpath"], "tier1", "Test Suite")

    return {
        "repo_display_root": REPO_DISPLAY_ROOT,
        "version": OS_VERSION,
        "spec_hash": spec_hash,
        "spec_hash7": spec_hash7,
        "source_file_count": source_file_count,
        "counts": {
            "rules": len(rules),
            "skills": len(skills),
            "gates": len(gates),
            "proposals": len(proposals),
            "tests": len(tests_list),
            "bins": len(bins),
            "adapters": len(adapters),
            "templates": len(templates),
            "knowledge": len(knowledge),
            "blueprints": len(blueprints),
            "libs": len(libs),
            "rules_index_entries": int(rules_index_info["entry_count"]),
            "rules_index_tokens": int(rules_index_info["tokens"]),
            "router_tokens": int(router_check["proxy_tokens"]),
            "router_proxy_tokens": int(router_check["proxy_tokens"]),
            "router_warn_limit": int(router_check["warn_limit"]),
            "router_hard_limit": int(router_check["hard_limit"]),
            "router_limit": int(router_check["hard_limit"]),
            "router_absolute_max": int(router_check["absolute_max"]),
        },
        "router": router_check,
        "rules": rules,
        "rules_index": rules_index_info,
        "skills": skills,
        "gates": gates,
        "proposals": proposals,
        "tests": tests_list,
        "bins": bins,
        "adapters": adapters,
        "templates": templates,
        "schema": schema_info,
        "knowledge": knowledge,
        "blueprints": blueprints,
        "libs": libs,
        "files": files_map,
    }


# ---------------------------------------------------------------------------
# Pure SVG 1.1 Blueprint Renderers
# Allowed elements ONLY: defs, linearGradient, stop, marker, pattern, g,
# rect, line, path, polygon, circle, text, tspan.
# ---------------------------------------------------------------------------


def _inventory_badge_text(inv: dict[str, Any]) -> str:
    c = inv["counts"]
    warn_lim = c.get("router_warn_limit", DEFAULT_ROUTER_WARN_LIMIT)
    hard_lim = c.get("router_hard_limit", c.get("router_limit", DEFAULT_ROUTER_HARD_LIMIT))
    return (
        f"Rules: {c['rules']} | Skills: {c['skills']} | Gates: {c['gates']} "
        f"| Proposals: {c.get('proposals', 0)} "
        f"| Router: {c['router_tokens']} ({warn_lim}/{hard_lim} proxy tok) "
        f"| #{inv['spec_hash7']}"
    )


def _svg_defs(prefix: str) -> str:
    return (
        "<defs>"
        f'<pattern id="{prefix}_grid" width="24" height="24" patternUnits="userSpaceOnUse">'
        '<path d="M 24 0 L 0 0 0 24" fill="none" stroke="#111c33" stroke-width="1"/>'
        "</pattern>"
        f'<linearGradient id="{prefix}_bg" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#070b14"/>'
        '<stop offset="100%" stop-color="#0a1120"/>'
        "</linearGradient>"
        f'<linearGradient id="{prefix}_panel" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#111b30"/>'
        '<stop offset="100%" stop-color="#0d1526"/>'
        "</linearGradient>"
        f'<linearGradient id="{prefix}_hdr" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0%" stop-color="#0f172a"/>'
        '<stop offset="100%" stop-color="#13203a"/>'
        "</linearGradient>"
        f'<marker id="{prefix}_arr_cyan" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M 0 1 L 9 5 L 0 9 z" fill="#38bdf8"/>'
        "</marker>"
        f'<marker id="{prefix}_arr_cyan_rev" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M 9 1 L 0 5 L 9 9 z" fill="#38bdf8"/>'
        "</marker>"
        f'<marker id="{prefix}_arr_indigo" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M 0 1 L 9 5 L 0 9 z" fill="#818cf8"/>'
        "</marker>"
        f'<marker id="{prefix}_arr_emerald" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M 0 1 L 9 5 L 0 9 z" fill="#34d399"/>'
        "</marker>"
        f'<marker id="{prefix}_arr_amber" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M 0 1 L 9 5 L 0 9 z" fill="#fbbf24"/>'
        "</marker>"
        f'<marker id="{prefix}_arr_rose" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M 0 1 L 9 5 L 0 9 z" fill="#fb7185"/>'
        "</marker>"
        f'<marker id="{prefix}_arr_slate" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
        '<path d="M 0 1 L 9 5 L 0 9 z" fill="#94a3b8"/>'
        "</marker>"
        "</defs>"
    )


def _svg_wrap(w: int, h: int, prefix: str, body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
        f"{_svg_defs(prefix)}"
        f'<rect x="0" y="0" width="{w}" height="{h}" fill="url(#{prefix}_bg)"/>'
        f'<rect x="0" y="0" width="{w}" height="{h}" fill="url(#{prefix}_grid)"/>'
        f"{body}"
        "</svg>\n"
    )


def _svg_uml_frame(w: int, h: int, kind: str, title: str, badge_text: str, pentagon_w: int) -> str:
    x0, y0 = 16, 16
    fw, fh = w - 32, h - 32
    px_end = x0 + pentagon_w
    py_end = y0 + 34
    notch = 14
    badge_w = 708
    badge_x = w - 24 - badge_w
    badge_cx = badge_x + badge_w / 2
    return (
        "<g>"
        f'<rect x="{x0}" y="{y0}" width="{fw}" height="{fh}" rx="10" fill="none" stroke="#1e293b" stroke-width="1.5"/>'
        f'<polygon points="{x0},{y0} {px_end},{y0} {px_end},{py_end - notch} {px_end - notch},{py_end} {x0},{py_end}" '
        'fill="#111c33" stroke="#38bdf8" stroke-width="1.4"/>'
        f'<text x="{x0 + 14}" y="{y0 + 22}" font-family="{MONO_FONT}" font-size="12" fill="#e2e8f0">'
        f'<tspan font-weight="700" fill="#38bdf8">{_esc(kind)}</tspan>'
        f'<tspan dx="6" font-weight="600" fill="#e2e8f0">{_esc(title)}</tspan>'
        "</text>"
        f'<rect x="{badge_x}" y="{y0 + 5}" width="{badge_w}" height="24" rx="6" fill="#0f172a" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="{badge_cx:.1f}" y="{y0 + 21}" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">'
        f"{_esc(badge_text)}"
        "</text>"
        "</g>"
    )


def _render_svg_00_overview(inv: dict[str, Any]) -> str:
    c = inv["counts"]
    n_rules = c["rules"]
    n_skills = c["skills"]
    n_gates = c["gates"]
    n_props = c.get("proposals", 0)
    r_tok = c["router_tokens"]
    r_warn = c.get("router_warn_limit", DEFAULT_ROUTER_WARN_LIMIT)
    r_hard = c.get("router_hard_limit", c.get("router_limit", DEFAULT_ROUTER_HARD_LIMIT))
    badge = _inventory_badge_text(inv)
    router_ok = "PASS" if inv["router"].get("ok") else "CHECK"
    if inv["router"].get("ok") and inv["router"].get("warn"):
        router_ok = "WARN"
    router_color = "#34d399" if inv["router"].get("ok") and not inv["router"].get("warn") else (
        "#fbbf24" if inv["router"].get("ok") else "#fb7185"
    )

    parts: list[str] = []
    # Header Bar
    parts.append(
        "<g>"
        '<rect x="16" y="14" width="1168" height="66" rx="10" fill="url(#ov_hdr)" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="32" y="40" font-family="{SANS_FONT}" font-size="17" font-weight="700" fill="#e2e8f0">'
        f'{_esc("AI-Native Personal Engineering OS v2.6 — Zero-Lock-In 2-Tier & 4-Agent Architecture")}'
        "</text>"
        '<rect x="32" y="49" width="700" height="23" rx="5" fill="#070b14" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="382" y="64" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#38bdf8">'
        f"{_esc(badge)}"
        "</text>"
        '<rect x="744" y="49" width="424" height="23" rx="5" fill="#070b14" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="956" y="64" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">'
        f'{_esc(f"macOS · Ubuntu · Docker | Stdlib 3.11+ | Zero-Lock-In | {router_ok}")}'
        "</text>"
        "</g>"
    )

    # Left Column: Tier 1 Host & SSOT
    parts.append(
        "<g>"
        '<rect x="24" y="96" width="320" height="284" rx="10" fill="url(#ov_panel)" stroke="#38bdf8" stroke-width="1.6"/>'
        '<rect x="24" y="96" width="320" height="38" rx="10" fill="#0f2338" stroke="#38bdf8" stroke-width="1"/>'
        f'<text x="184" y="114" text-anchor="middle" font-family="{SANS_FONT}" font-size="13" font-weight="700" fill="#e2e8f0">'
        f'{_esc("Tier 1 Host (~/my-engineering-os)")}'
        "</text>"
        f'<text x="184" y="128" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#38bdf8">'
        f'{_esc("policy.toml Authority · Read-Only Symlink SSOT")}'
        "</text>"
        '<rect x="40" y="146" width="288" height="48" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="52" y="166" font-family="{SANS_FONT}" font-size="12" font-weight="600" fill="#e2e8f0">'
        f'{_esc(f"Rules ({n_rules}) + rules/index.md")}'
        "</text>"
        f'<text x="52" y="184" font-family="{MONO_FONT}" font-size="9.3" fill="#94a3b8">'
        f'{_esc("index.md retrieval · Bad/Good + delete_cond")}'
        "</text>"
        '<rect x="40" y="202" width="288" height="48" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="52" y="222" font-family="{SANS_FONT}" font-size="12" font-weight="600" fill="#e2e8f0">'
        f'{_esc(f"Skills ({n_skills}) & Host policy.toml")}'
        "</text>"
        f'<text x="52" y="240" font-family="{MONO_FONT}" font-size="9.3" fill="#94a3b8">'
        f'{_esc(f"01..{n_skills:02d} skills · exclusions & budget bounds")}'
        "</text>"
        '<rect x="40" y="258" width="288" height="48" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="52" y="278" font-family="{SANS_FONT}" font-size="12" font-weight="600" fill="#e2e8f0">'
        f'{_esc("Standalone Templates (0 os-run)")}'
        "</text>"
        f'<text x="52" y="296" font-family="{MONO_FONT}" font-size="9.3" fill="{router_color}">'
        f'{_esc(f"Router: {r_tok} ({r_warn}/{r_hard} proxy tok · 0 code)")}'
        "</text>"
        '<rect x="40" y="314" width="288" height="52" rx="7" fill="#0a1222" stroke="#34d399" stroke-width="1.2"/>'
        f'<text x="52" y="335" font-family="{SANS_FONT}" font-size="12" font-weight="600" fill="#34d399">'
        f'{_esc(f"Gates ({n_gates} AST) & Proposals ({n_props})")}'
        "</text>"
        f'<text x="52" y="353" font-family="{MONO_FONT}" font-size="9.3" fill="#94a3b8">'
        f'{_esc("detectors/*.py | gates/proposals/*.md")}'
        "</text>"
        "</g>"
    )

    # Center Column: 4-Agent Universal Adapter
    parts.append(
        "<g>"
        '<rect x="424" y="96" width="352" height="284" rx="10" fill="url(#ov_panel)" stroke="#818cf8" stroke-width="1.6"/>'
        '<rect x="424" y="96" width="352" height="38" rx="10" fill="#181c3a" stroke="#818cf8" stroke-width="1"/>'
        f'<text x="600" y="114" text-anchor="middle" font-family="{SANS_FONT}" font-size="13" font-weight="700" fill="#e2e8f0">'
        f'{_esc("4-Agent Universal Adapter")}'
        "</text>"
        f'<text x="600" y="128" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#818cf8">'
        f'{_esc("Passive Hooks vs Selective os-run · Dedup")}'
        "</text>"
        '<rect x="440" y="146" width="154" height="54" rx="7" fill="#0a1222" stroke="#38bdf8" stroke-width="1.1"/>'
        f'<text x="517" y="168" text-anchor="middle" font-family="{MONO_FONT}" font-size="12" font-weight="700" fill="#38bdf8">claude</text>'
        f'<text x="517" y="186" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">PostToolUse Passive</text>'
        '<rect x="606" y="146" width="154" height="54" rx="7" fill="#0a1222" stroke="#818cf8" stroke-width="1.1"/>'
        f'<text x="683" y="168" text-anchor="middle" font-family="{MONO_FONT}" font-size="12" font-weight="700" fill="#818cf8">codex</text>'
        f'<text x="683" y="186" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">index.md + os-run --</text>'
        '<rect x="440" y="210" width="154" height="54" rx="7" fill="#0a1222" stroke="#34d399" stroke-width="1.1"/>'
        f'<text x="517" y="232" text-anchor="middle" font-family="{MONO_FONT}" font-size="12" font-weight="700" fill="#34d399">oh-my-pi</text>'
        f'<text x="517" y="250" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">ext.ts (OS_RUN dedup)</text>'
        '<rect x="606" y="210" width="154" height="54" rx="7" fill="#0a1222" stroke="#fbbf24" stroke-width="1.1"/>'
        f'<text x="683" y="232" text-anchor="middle" font-family="{MONO_FONT}" font-size="12" font-weight="700" fill="#fbbf24">agy</text>'
        f'<text x="683" y="250" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">Skills + index + os-run</text>'
        '<rect x="440" y="276" width="320" height="90" rx="8" fill="#0c1528" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="600" y="297" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#e2e8f0">'
        f'{_esc("redact() + policy.toml Filter + Tier 2")}'
        "</text>"
        f'<text x="600" y="317" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.4" fill="#38bdf8">'
        f'{_esc("os-run -- <cmd> (OS_RUN_ACTIVE=1 · exact rc)")}'
        "</text>"
        f'<text x="600" y="335" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.4" fill="#fbbf24">'
        f'{_esc("os-capture (redact() · policy.toml · exit 0)")}'
        "</text>"
        f'<text x="600" y="353" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.0" fill="#94a3b8">'
        f'{_esc("Tier 2: --adopt (0B) | opt staged pre-commit")}'
        "</text>"
        "</g>"
    )

    # Right Column: 2-Stage Stack-Branched Curator
    parts.append(
        "<g>"
        '<rect x="856" y="96" width="320" height="284" rx="10" fill="url(#ov_panel)" stroke="#34d399" stroke-width="1.6"/>'
        '<rect x="856" y="96" width="320" height="38" rx="10" fill="#0d2621" stroke="#34d399" stroke-width="1"/>'
        f'<text x="1016" y="114" text-anchor="middle" font-family="{SANS_FONT}" font-size="13" font-weight="700" fill="#e2e8f0">'
        f'{_esc("2-Stage Stack-Branched Curator")}'
        "</text>"
        f'<text x="1016" y="128" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#34d399">'
        f'{_esc("04:00 Batch · Isolated /tmp Worktree")}'
        "</text>"
        '<rect x="872" y="146" width="288" height="48" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="884" y="166" font-family="{SANS_FONT}" font-size="11.5" font-weight="600" fill="#e2e8f0">'
        f'{_esc("1. launchd / systemd / cron")}'
        "</text>"
        f'<text x="884" y="184" font-family="{MONO_FONT}" font-size="9.3" fill="#94a3b8">'
        f'{_esc("install-scheduler · per-user flock lock")}'
        "</text>"
        '<rect x="872" y="202" width="288" height="48" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="884" y="222" font-family="{SANS_FONT}" font-size="11.5" font-weight="600" fill="#fbbf24">'
        f'{_esc("2. Stage 1: 0-Token SQLite & Doc Rot")}'
        "</text>"
        f'<text x="884" y="240" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">'
        f'{_esc("<0.15s · skip worktree if 0 candidates")}'
        "</text>"
        '<rect x="872" y="258" width="288" height="48" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="884" y="278" font-family="{SANS_FONT}" font-size="11.5" font-weight="600" fill="#818cf8">'
        f'{_esc("3. Stage 2: Stack-Branched /tmp WT")}'
        "</text>"
        f'<text x="884" y="296" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">'
        f'{_esc("Python -> AST | Non-Py -> rule + proposals")}'
        "</text>"
        '<rect x="872" y="314" width="288" height="52" rx="7" fill="#0a1222" stroke="#34d399" stroke-width="1.2"/>'
        f'<text x="884" y="335" font-family="{SANS_FONT}" font-size="11.5" font-weight="600" fill="#34d399">'
        f'{_esc("4. Morning PR Gate (os-review)")}'
        "</text>"
        f'<text x="884" y="353" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">'
        f'{_esc("rebuild rules/index.md + os-render-docs")}'
        "</text>"
        "</g>"
    )

    # Bottom Left: SQLite 3 (WAL) Async Event Ledger
    parts.append(
        "<g>"
        '<rect x="24" y="416" width="752" height="106" rx="10" fill="url(#ov_panel)" stroke="#fbbf24" stroke-width="1.5"/>'
        f'<text x="40" y="440" font-family="{SANS_FONT}" font-size="13" font-weight="700" fill="#fbbf24">'
        f'{_esc("SQLite 3 (WAL) Redacted Event Ledger — state/events.db")}'
        "</text>"
        f'<text x="760" y="440" text-anchor="end" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">'
        f'{_esc("redact() + project_id + 90d Dedup · TRUNCATE Fallback")}'
        "</text>"
        '<rect x="40" y="454" width="228" height="52" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.1"/>'
        f'<text x="52" y="474" font-family="{MONO_FONT}" font-size="11" font-weight="700" fill="#e2e8f0">events</text>'
        f'<text x="52" y="492" font-family="{MONO_FONT}" font-size="9.3" fill="#94a3b8">redact() + project_id + rc</text>'
        '<rect x="284" y="454" width="242" height="52" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.1"/>'
        f'<text x="296" y="474" font-family="{MONO_FONT}" font-size="11" font-weight="700" fill="#38bdf8">v_promotion_candidates</text>'
        f'<text x="296" y="492" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">{_esc("project_spread (git-common-dir)")}</text>'
        '<rect x="542" y="454" width="218" height="52" rx="7" fill="#0a1222" stroke="#1e293b" stroke-width="1.1"/>'
        f'<text x="554" y="474" font-family="{MONO_FONT}" font-size="11" font-weight="700" fill="#34d399">rule_registry</text>'
        f'<text x="554" y="492" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">scope + soft_rule | hard_gate</text>'
        "</g>"
    )

    # Bottom Right: Python Load Summary Badge
    parts.append(
        "<g>"
        '<rect x="800" y="416" width="376" height="106" rx="10" fill="url(#ov_panel)" stroke="#38bdf8" stroke-width="1.4"/>'
        f'<text x="816" y="439" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#e2e8f0">'
        f'{_esc("100% Python Stdlib — Resource & Proxy Budget")}'
        "</text>"
        '<rect x="816" y="449" width="166" height="24" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="899" y="465" text-anchor="middle" font-family="{MONO_FONT}" font-size="10" fill="#34d399">Idle RAM: 0 MB</text>'
        '<rect x="994" y="449" width="166" height="24" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="1077" y="465" text-anchor="middle" font-family="{MONO_FONT}" font-size="10" fill="#38bdf8">Target Repo: 0B (--adopt)</text>'
        '<rect x="816" y="483" width="344" height="26" rx="5" fill="#07101f" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="988" y="500" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.0" font-weight="600" fill="#fbbf24">'
        f'{_esc("500/800/1200 proxy tok | Hook ~25ms | Stage1 <0.15s")}'
        "</text>"
        "</g>"
    )

    # Connectors
    parts.append(
        "<g>"
        '<line x1="348" y1="214" x2="420" y2="214" stroke="#38bdf8" stroke-width="2" '
        'marker-start="url(#ov_arr_cyan_rev)" marker-end="url(#ov_arr_cyan)"/>'
        f'<text x="384" y="203" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#38bdf8">Symlink</text>'
        f'<text x="384" y="230" text-anchor="middle" font-family="{MONO_FONT}" font-size="9" fill="#94a3b8">index.md</text>'
        '<line x1="600" y1="380" x2="600" y2="412" stroke="#fbbf24" stroke-width="2" marker-end="url(#ov_arr_amber)"/>'
        f'<text x="610" y="401" font-family="{MONO_FONT}" font-size="9.2" fill="#fbbf24">redact() + WAL (~25ms)</text>'
        '<path d="M 776 446 L 818 446 L 818 226 L 852 226" fill="none" stroke="#34d399" stroke-width="2" '
        'stroke-dasharray="6,4" marker-end="url(#ov_arr_emerald)"/>'
        f'<text x="818" y="216" text-anchor="middle" font-family="{MONO_FONT}" font-size="9" fill="#34d399">90d Query</text>'
        '<path d="M 1016 96 L 1016 86 L 184 86 L 184 93" fill="none" stroke="#34d399" stroke-width="1.6" '
        'stroke-dasharray="5,4" marker-end="url(#ov_arr_emerald)"/>'
        f'<text x="600" y="92" text-anchor="middle" font-family="{MONO_FONT}" font-size="9" fill="#34d399">'
        f'{_esc("Morning PR Merge (curate/* -> main) + index.md + os-render-docs")}'
        "</text>"
        "</g>"
    )
    return _svg_wrap(1200, 540, "ov", "".join(parts))


def _render_svg_01_composite(inv: dict[str, Any]) -> str:
    c = inv["counts"]
    n_rules = c["rules"]
    n_skills = c["skills"]
    n_gates = c["gates"]
    n_props = c.get("proposals", 0)
    n_bins = c["bins"]
    n_tests = c.get("tests", 0)
    n_idx_entries = c.get("rules_index_entries", 0)
    r_tok = c["router_tokens"]
    r_warn = c.get("router_warn_limit", DEFAULT_ROUTER_WARN_LIMIT)
    r_hard = c.get("router_hard_limit", c.get("router_limit", DEFAULT_ROUTER_HARD_LIMIT))
    badge = _inventory_badge_text(inv)

    parts: list[str] = [
        _svg_uml_frame(
            1200,
            620,
            "cmp",
            "PersonalEngineeringOS_v26_ZeroLockIn",
            badge,
            pentagon_w=380,
        )
    ]

    # Classifier 1: Tier 1
    parts.append(
        "<g>"
        '<rect x="38" y="76" width="330" height="444" rx="8" fill="url(#cmp_panel)" stroke="#38bdf8" stroke-width="1.6"/>'
        '<rect x="38" y="76" width="330" height="52" rx="8" fill="#0f2338" stroke="#38bdf8" stroke-width="1"/>'
        f'<text x="203" y="92" text-anchor="middle" font-family="{MONO_FONT}" font-size="10" fill="#38bdf8">{_esc("«system»")}</text>'
        f'<text x="203" y="108" text-anchor="middle" font-family="{SANS_FONT}" font-size="12.5" font-weight="700" fill="#e2e8f0">'
        f'{_esc("Tier 1: Host & ~/my-engineering-os")}'
        "</text>"
        f'<text x="203" y="122" text-anchor="middle" font-family="{MONO_FONT}" font-size="9" fill="#94a3b8">'
        f'{_esc("(policy.toml + Read-Only SSOT)")}'
        "</text>"
        '<rect x="54" y="138" width="298" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="66" y="157" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">'
        f'{_esc(f"rules [{n_rules}] + rules/index.md [{n_idx_entries}]")}'
        "</text>"
        f'<text x="66" y="174" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">On-demand retrieval (&lt;=25 / &lt;=350t)</text>'
        '<rect x="54" y="194" width="298" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="66" y="213" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">'
        f'{_esc(f"policy.toml + skills [{n_skills}]")}'
        "</text>"
        f'<text x="66" y="230" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">exclusions · 500/800/1200 bounds</text>'
        '<rect x="54" y="250" width="298" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="66" y="269" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">'
        f'{_esc(f"templates : AGENTS.router.md [{n_tests}t]")}'
        "</text>"
        f'<text x="66" y="286" font-family="{MONO_FONT}" font-size="9.2" fill="#38bdf8">'
        f'{_esc(f"{r_tok}t ({r_warn}/{r_hard} proxy tok) · 0 fenced")}'
        "</text>"
        '<rect x="54" y="306" width="298" height="46" rx="5" fill="#0a1222" stroke="#fbbf24" stroke-width="1.1"/>'
        f'<text x="66" y="325" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#fbbf24">ledger : state/events.db (WAL)</text>'
        f'<text x="66" y="342" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">redact() + project_id + spread</text>'
        '<rect x="54" y="362" width="298" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="66" y="381" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">'
        f'{_esc(f"renderer : os-render-docs [{n_bins} CLIs]")}'
        "</text>"
        f'<text x="66" y="398" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">Zero-Rot SVG + HTML + README</text>'
        '<rect x="54" y="418" width="298" height="46" rx="5" fill="#0a1222" stroke="#34d399" stroke-width="1.1"/>'
        f'<text x="66" y="437" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#34d399">'
        f'{_esc(f"gates : AST [{n_gates}] & proposals [{n_props}]")}'
        "</text>"
        f'<text x="66" y="454" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">detectors/*.py | proposals/*.md</text>'
        '<rect x="361" y="156" width="14" height="14" fill="#070b14" stroke="#38bdf8" stroke-width="1.6"/>'
        f'<text x="354" y="148" text-anchor="end" font-family="{MONO_FONT}" font-size="9.5" fill="#38bdf8">p_symlink</text>'
        '<rect x="361" y="322" width="14" height="14" fill="#070b14" stroke="#fbbf24" stroke-width="1.6"/>'
        f'<text x="354" y="314" text-anchor="end" font-family="{MONO_FONT}" font-size="9.5" fill="#fbbf24">p_wal_append</text>'
        '<rect x="196" y="513" width="14" height="14" fill="#070b14" stroke="#34d399" stroke-width="1.6"/>'
        f'<text x="216" y="510" font-family="{MONO_FONT}" font-size="9.5" fill="#34d399">p_hard_gate</text>'
        "</g>"
    )

    # Classifier 2: Multi-Agent CLI Runtime
    parts.append(
        "<g>"
        '<rect x="444" y="76" width="312" height="444" rx="8" fill="url(#cmp_panel)" stroke="#818cf8" stroke-width="1.6"/>'
        '<rect x="444" y="76" width="312" height="52" rx="8" fill="#181c3a" stroke="#818cf8" stroke-width="1"/>'
        f'<text x="600" y="92" text-anchor="middle" font-family="{MONO_FONT}" font-size="10" fill="#818cf8">{_esc("«runtime»")}</text>'
        f'<text x="600" y="108" text-anchor="middle" font-family="{SANS_FONT}" font-size="12.5" font-weight="700" fill="#e2e8f0">'
        f'{_esc("Multi-Agent CLI Runtime")}'
        "</text>"
        f'<text x="600" y="122" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#cbd5e1">'
        f'{_esc("(claude | codex | omp | agy)")}'
        "</text>"
        '<rect x="460" y="138" width="280" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="472" y="157" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#38bdf8">claude : settings.json + index</text>'
        f'<text x="472" y="174" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">{_esc("PostToolUse -> os-capture (dedup)")}</text>'
        '<rect x="460" y="194" width="280" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="472" y="213" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#818cf8">codex : AGENTS.md + rules-index</text>'
        f'<text x="472" y="230" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">os-run -- &lt;gate&gt; (single cmd)</text>'
        '<rect x="460" y="250" width="280" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="472" y="269" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#34d399">oh-my-pi : os-capture-ext.ts</text>'
        f'<text x="472" y="286" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">skip OS_RUN_ACTIVE / BOT_DAEMON</text>'
        '<rect x="460" y="306" width="280" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="472" y="325" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#fbbf24">agy : ~/.gemini/antigravity</text>'
        f'<text x="472" y="342" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">Skills + global-base + rules-index</text>'
        '<rect x="460" y="362" width="280" height="46" rx="5" fill="#0a1222" stroke="#38bdf8" stroke-width="1.1"/>'
        f'<text x="472" y="381" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">os-run : OS_RUN_ACTIVE=1</text>'
        f'<text x="472" y="398" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">policy.toml filter + redact()</text>'
        '<rect x="460" y="418" width="280" height="46" rx="5" fill="#0a1222" stroke="#fbbf24" stroke-width="1.1"/>'
        f'<text x="472" y="437" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#fbbf24">os-capture : Fail-Open Sink</text>'
        f'<text x="472" y="454" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">redact() + project_id + exit 0</text>'
        '<rect x="437" y="156" width="14" height="14" fill="#070b14" stroke="#38bdf8" stroke-width="1.6"/>'
        '<rect x="437" y="322" width="14" height="14" fill="#070b14" stroke="#fbbf24" stroke-width="1.6"/>'
        '<rect x="749" y="156" width="14" height="14" fill="#070b14" stroke="#818cf8" stroke-width="1.6"/>'
        f'<text x="742" y="148" text-anchor="end" font-family="{MONO_FONT}" font-size="9.5" fill="#818cf8">p_router</text>'
        '<rect x="749" y="378" width="14" height="14" fill="#070b14" stroke="#38bdf8" stroke-width="1.6"/>'
        f'<text x="742" y="370" text-anchor="end" font-family="{MONO_FONT}" font-size="9.5" fill="#38bdf8">p_os_run</text>'
        "</g>"
    )

    # Classifier 3: Tier 2 Standalone Project & Isolated Curation Worktree
    parts.append(
        "<g>"
        '<rect x="832" y="76" width="330" height="444" rx="8" fill="url(#cmp_panel)" stroke="#34d399" stroke-width="1.6"/>'
        '<rect x="832" y="76" width="330" height="52" rx="8" fill="#0d2621" stroke="#34d399" stroke-width="1"/>'
        f'<text x="997" y="92" text-anchor="middle" font-family="{MONO_FONT}" font-size="10" fill="#34d399">{_esc("«system»")}</text>'
        f'<text x="997" y="108" text-anchor="middle" font-family="{SANS_FONT}" font-size="12.5" font-weight="700" fill="#e2e8f0">'
        f'{_esc("Tier 2: Standalone Repository")}'
        "</text>"
        f'<text x="997" y="122" text-anchor="middle" font-family="{MONO_FONT}" font-size="9" fill="#cbd5e1">'
        f'{_esc("& Isolated Curation Worktree")}'
        "</text>"
        '<rect x="848" y="138" width="298" height="46" rx="5" fill="#0a1222" stroke="#818cf8" stroke-width="1.1"/>'
        f'<text x="860" y="157" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">AGENTS.md (Standalone SSOT)</text>'
        f'<text x="860" y="174" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">{_esc("500/800 proxy tok · 0 os-run refs")}</text>'
        '<rect x="848" y="194" width="298" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="860" y="213" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">os-init-project --adopt (0B)</text>'
        f'<text x="860" y="230" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">writes ONLY host policy.toml</text>'
        '<rect x="848" y="250" width="298" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="860" y="269" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">opt --install-hook (pre-commit)</text>'
        f'<text x="860" y="286" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">git show :AGENTS.md | budget</text>'
        '<rect x="848" y="306" width="298" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="860" y="325" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">{_esc("pre-commit.user Fallback")}</text>'
        f'<text x="860" y="342" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">{_esc("warn if absent · preserve user rc")}</text>'
        '<rect x="848" y="362" width="298" height="46" rx="5" fill="#0a1222" stroke="#34d399" stroke-width="1.1"/>'
        f'<text x="860" y="381" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#34d399">/tmp/os-curate-YYYYMMDD</text>'
        f'<text x="860" y="398" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">stack-branched AST / proposals</text>'
        '<rect x="848" y="418" width="298" height="46" rx="5" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>'
        f'<text x="860" y="437" font-family="{MONO_FONT}" font-size="10.2" font-weight="600" fill="#e2e8f0">{_esc("curate/* -> Morning PR Gate")}</text>'
        f'<text x="860" y="454" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">os-review apply -> rules/index.md</text>'
        '<rect x="825" y="156" width="14" height="14" fill="#070b14" stroke="#818cf8" stroke-width="1.6"/>'
        '<rect x="825" y="378" width="14" height="14" fill="#070b14" stroke="#38bdf8" stroke-width="1.6"/>'
        '<rect x="914" y="513" width="14" height="14" fill="#070b14" stroke="#34d399" stroke-width="1.6"/>'
        f'<text x="934" y="510" text-anchor="start" font-family="{MONO_FONT}" font-size="9.5" fill="#34d399">p_worktree_iso</text>'
        '<rect x="1062" y="513" width="14" height="14" fill="#070b14" stroke="#fb7185" stroke-width="1.6"/>'
        f'<text x="1082" y="510" text-anchor="start" font-family="{MONO_FONT}" font-size="9.5" fill="#fb7185">p_hard_gate</text>'
        "</g>"
    )

    # Stereotyped Connectors between Ports
    parts.append(
        "<g>"
        '<line x1="375" y1="163" x2="434" y2="163" stroke="#38bdf8" stroke-width="2" '
        'marker-start="url(#cmp_arr_cyan_rev)" marker-end="url(#cmp_arr_cyan)"/>'
        f'<text x="406" y="152" text-anchor="middle" font-family="{MONO_FONT}" font-size="8.2" fill="#38bdf8">{_esc("«symlink+idx»")}</text>'
        '<line x1="437" y1="329" x2="378" y2="329" stroke="#fbbf24" stroke-width="2" marker-end="url(#cmp_arr_amber)"/>'
        f'<text x="406" y="318" text-anchor="middle" font-family="{MONO_FONT}" font-size="8.2" fill="#fbbf24">{_esc("«redact+WAL»")}</text>'
        '<line x1="763" y1="163" x2="822" y2="163" stroke="#818cf8" stroke-width="2" marker-end="url(#cmp_arr_indigo)"/>'
        f'<text x="794" y="152" text-anchor="middle" font-family="{MONO_FONT}" font-size="8.2" fill="#818cf8">{_esc("«--adopt 0B»")}</text>'
        '<line x1="766" y1="385" x2="822" y2="385" stroke="#38bdf8" stroke-width="2" '
        'marker-start="url(#cmp_arr_cyan_rev)" marker-end="url(#cmp_arr_cyan)"/>'
        f'<text x="794" y="374" text-anchor="middle" font-family="{MONO_FONT}" font-size="8.2" fill="#38bdf8">{_esc("«exec/dedup»")}</text>'
        '<path d="M 921 527 L 921 552 L 260 552 L 260 523" fill="none" stroke="#34d399" stroke-width="1.8" '
        'stroke-dasharray="6,4" marker-end="url(#cmp_arr_emerald)"/>'
        f'<text x="590" y="547" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#34d399">'
        f'{_esc("«worktree isolation»  /tmp/os-curate -> AST / proposals -> rules/index.md -> main")}'
        "</text>"
        '<path d="M 203 527 L 203 576 L 1069 576 L 1069 530" fill="none" stroke="#fb7185" stroke-width="1.8" '
        'marker-end="url(#cmp_arr_rose)"/>'
        f'<text x="636" y="571" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#fb7185">'
        f'{_esc("«enforce hard gate»  AST detectors + staged-blob check-router-budget (500/800 proxy tok)")}'
        "</text>"
        f'<text x="38" y="596" font-family="{MONO_FONT}" font-size="9.5" fill="#64748b">'
        f'{_esc("UML 2.5 Composite Structure  |  □ Boundary Port  |  ─── Assembly  |  - - -> Stack-Branched Worktree Flow")}'
        "</text>"
        "</g>"
    )
    return _svg_wrap(1200, 620, "cmp", "".join(parts))


def _render_svg_02_activity(inv: dict[str, Any]) -> str:
    badge = _inventory_badge_text(inv)

    parts: list[str] = [
        _svg_uml_frame(
            1200,
            680,
            "act",
            "DaySession_Capture_And_NightlyCuration",
            badge,
            pentagon_w=416,
        )
    ]

    lanes = [
        (68, 134, "1. Developer", "통제자", "#38bdf8", "#0b1628"),
        (202, 138, "2. 4-Agent CLI", "(Passive / os-run)", "#818cf8", "#0e1428"),
        (340, 138, "3. Host Policy & WAL", "policy.toml + redact()", "#fbbf24", "#121726"),
        (478, 172, "4. Nightly Batch Daemon", "(Stack-Branched /tmp)", "#34d399", "#0b1b1d"),
    ]
    for ly, lh, l1, l2, accent, fill in lanes:
        parts.append(
            "<g>"
            f'<rect x="28" y="{ly}" width="1144" height="{lh}" fill="{fill}" stroke="#1e293b" stroke-width="1.2"/>'
            f'<rect x="28" y="{ly}" width="176" height="{lh}" fill="#0f172a" stroke="#1e293b" stroke-width="1.2"/>'
            f'<line x1="28" y1="{ly}" x2="28" y2="{ly + lh}" stroke="{accent}" stroke-width="3.5"/>'
            f'<text x="116" y="{ly + lh / 2 - 5:.1f}" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="{accent}">'
            f"{_esc(l1)}"
            "</text>"
            f'<text x="116" y="{ly + lh / 2 + 13:.1f}" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">'
            f"{_esc(l2)}"
            "</text>"
            "</g>"
        )

    # Lane 1 actions
    parts.append(
        "<g>"
        '<circle cx="234" cy="135" r="10" fill="#38bdf8"/>'
        '<rect x="266" y="106" width="164" height="58" rx="12" fill="#0f172a" stroke="#38bdf8" stroke-width="1.5"/>'
        f'<text x="348" y="130" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#e2e8f0">⑤ Research</text>'
        f'<text x="348" y="149" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">05-research + index.md</text>'
        '<rect x="464" y="106" width="184" height="58" rx="12" fill="#0f172a" stroke="#38bdf8" stroke-width="1.5"/>'
        f'<text x="556" y="130" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#e2e8f0">{_esc("① Plan & ② Test 승인")}</text>'
        f'<text x="556" y="149" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">01-plan-gate + 02-test-first</text>'
        '<rect x="758" y="106" width="190" height="58" rx="12" fill="#0f172a" stroke="#38bdf8" stroke-width="1.5"/>'
        f'<text x="853" y="130" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#e2e8f0">{_esc("④ Impact & ⑥ Walkthrough")}</text>'
        f'<text x="853" y="149" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">04-impact + 06-walkthrough</text>'
        '<rect x="984" y="106" width="168" height="58" rx="12" fill="#0f172a" stroke="#34d399" stroke-width="1.5"/>'
        f'<text x="1068" y="130" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#34d399">⑦ re0-git Handoff</text>'
        f'<text x="1068" y="149" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">07-re0-handoff</text>'
        "</g>"
    )

    # Lane 2 actions
    parts.append(
        "<g>"
        '<rect x="464" y="242" width="184" height="58" rx="12" fill="#0f172a" stroke="#818cf8" stroke-width="1.5"/>'
        f'<text x="556" y="266" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#e2e8f0">{_esc("③ 소단위 구현 (<200줄)")}</text>'
        f'<text x="556" y="285" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">03-atomic + rules/index.md</text>'
        '<polygon points="736,245 766,271 736,297 706,271" fill="#0f172a" stroke="#fbbf24" stroke-width="1.8"/>'
        f'<text x="736" y="275" text-anchor="middle" font-family="{MONO_FONT}" font-size="10" font-weight="700" fill="#fbbf24">Gate?</text>'
        f'<text x="736" y="236" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#fbbf24">Gate / policy 통과?</text>'
        '<rect x="234" y="248" width="196" height="46" rx="8" fill="#0a1222" stroke="#1e293b" stroke-width="1.1"/>'
        f'<text x="332" y="268" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.8" fill="#818cf8">{_esc("AGENTS.md (500/800 proxy)")}</text>'
        f'<text x="332" y="284" text-anchor="middle" font-family="{MONO_FONT}" font-size="8.8" fill="#94a3b8">claude/omp | codex/agy os-run</text>'
        "</g>"
    )

    # Lane 3 actions
    parts.append(
        "<g>"
        '<rect x="464" y="380" width="210" height="58" rx="12" fill="#0f172a" stroke="#fb7185" stroke-width="1.5"/>'
        f'<text x="569" y="404" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#fb7185">policy.toml + redact()</text>'
        f'<text x="569" y="423" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">skip daemon · mask · exit 0</text>'
        '<rect x="708" y="380" width="212" height="58" rx="12" fill="#0f172a" stroke="#fbbf24" stroke-width="1.5"/>'
        f'<text x="814" y="404" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#fbbf24">90d Dedup + project_id</text>'
        f'<text x="814" y="423" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">git-common-dir + (sess, branch)</text>'
        '<rect x="954" y="380" width="198" height="58" rx="12" fill="#0f172a" stroke="#38bdf8" stroke-width="1.3"/>'
        f'<text x="1053" y="404" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#38bdf8">{_esc("Staged Hook & Live")}</text>'
        f'<text x="1053" y="423" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">git show :AGENTS.md + metrics</text>'
        "</g>"
    )

    # Lane 4 actions
    parts.append(
        "<g>"
        '<circle cx="238" cy="548" r="14" fill="#0f172a" stroke="#34d399" stroke-width="1.6"/>'
        '<line x1="238" y1="548" x2="238" y2="540" stroke="#34d399" stroke-width="1.6"/>'
        '<line x1="238" y1="548" x2="245" y2="548" stroke="#34d399" stroke-width="1.6"/>'
        f'<text x="238" y="577" text-anchor="middle" font-family="{MONO_FONT}" font-size="9" fill="#34d399">04:00</text>'
        '<rect x="276" y="519" width="166" height="58" rx="12" fill="#0f172a" stroke="#34d399" stroke-width="1.5"/>'
        f'<text x="359" y="543" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#e2e8f0">Stage 1: 0-Tok 스캔</text>'
        f'<text x="359" y="562" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">90d 후보 + Doc Rot GC</text>'
        '<polygon points="508,522 538,548 508,574 478,548" fill="#0f172a" stroke="#34d399" stroke-width="1.8"/>'
        f'<text x="508" y="552" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" font-weight="700" fill="#34d399">후보?</text>'
        f'<text x="508" y="512" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#34d399">Stage 1 후보 존재?</text>'
        '<circle cx="508" cy="622" r="11" fill="none" stroke="#94a3b8" stroke-width="1.6"/>'
        '<circle cx="508" cy="622" r="6" fill="#94a3b8"/>'
        f'<text x="526" y="626" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">{_esc("즉시 종료 (0 tok · <0.15s)")}</text>'
        '<rect x="582" y="519" width="162" height="58" rx="12" fill="#0f172a" stroke="#34d399" stroke-width="1.5"/>'
        f'<text x="663" y="543" text-anchor="middle" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#e2e8f0">/tmp Worktree 생성</text>'
        f'<text x="663" y="562" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">curate/YYYY-MM-DD</text>'
        '<rect x="774" y="519" width="194" height="58" rx="12" fill="#0f172a" stroke="#818cf8" stroke-width="1.5"/>'
        f'<text x="871" y="543" text-anchor="middle" font-family="{SANS_FONT}" font-size="11" font-weight="700" fill="#e2e8f0">AST / proposals / docs</text>'
        f'<text x="871" y="562" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">stack-branched + index.md</text>'
        '<rect x="998" y="519" width="134" height="58" rx="12" fill="#0f172a" stroke="#34d399" stroke-width="1.5"/>'
        f'<text x="1065" y="543" text-anchor="middle" font-family="{SANS_FONT}" font-size="11" font-weight="700" fill="#34d399">{_esc("Draft PR & 병합")}</text>'
        f'<text x="1065" y="562" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.2" fill="#94a3b8">os-review apply + index</text>'
        '<circle cx="1152" cy="548" r="10" fill="none" stroke="#34d399" stroke-width="1.6"/>'
        '<circle cx="1152" cy="548" r="5.5" fill="#34d399"/>'
        "</g>"
    )

    # Activity Connectors
    parts.append(
        "<g>"
        '<line x1="244" y1="135" x2="262" y2="135" stroke="#38bdf8" stroke-width="1.8" marker-end="url(#act_arr_cyan)"/>'
        '<line x1="430" y1="135" x2="460" y2="135" stroke="#38bdf8" stroke-width="1.8" marker-end="url(#act_arr_cyan)"/>'
        '<line x1="556" y1="164" x2="556" y2="238" stroke="#818cf8" stroke-width="1.8" marker-end="url(#act_arr_indigo)"/>'
        '<line x1="648" y1="271" x2="702" y2="271" stroke="#818cf8" stroke-width="1.8" marker-end="url(#act_arr_indigo)"/>'
        '<path d="M 766 271 L 853 271 L 853 168" fill="none" stroke="#34d399" stroke-width="1.8" marker-end="url(#act_arr_emerald)"/>'
        f'<text x="812" y="263" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#34d399">[PASS]</text>'
        '<line x1="948" y1="135" x2="980" y2="135" stroke="#38bdf8" stroke-width="1.8" marker-end="url(#act_arr_cyan)"/>'
        '<line x1="1068" y1="164" x2="1068" y2="376" stroke="#38bdf8" stroke-width="1.5" stroke-dasharray="5,4" marker-end="url(#act_arr_cyan)"/>'
        '<path d="M 736 297 L 736 358 L 569 358 L 569 376" fill="none" stroke="#fb7185" stroke-width="1.8" marker-end="url(#act_arr_rose)"/>'
        f'<text x="664" y="352" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#fb7185">[FAIL] redact + log</text>'
        '<path d="M 464 409 L 444 409 L 444 271 L 460 271" fill="none" stroke="#fb7185" stroke-width="1.6" '
        'stroke-dasharray="5,3" marker-end="url(#act_arr_rose)"/>'
        f'<text x="438" y="346" text-anchor="end" font-family="{MONO_FONT}" font-size="9" fill="#fb7185">fix loop</text>'
        '<line x1="674" y1="409" x2="704" y2="409" stroke="#fbbf24" stroke-width="1.8" marker-end="url(#act_arr_amber)"/>'
        '<path d="M 814 438 L 814 466 L 359 466 L 359 515" fill="none" stroke="#fbbf24" stroke-width="1.6" '
        'stroke-dasharray="5,4" marker-end="url(#act_arr_amber)"/>'
        '<line x1="252" y1="548" x2="272" y2="548" stroke="#34d399" stroke-width="1.8" marker-end="url(#act_arr_emerald)"/>'
        '<line x1="442" y1="548" x2="474" y2="548" stroke="#34d399" stroke-width="1.8" marker-end="url(#act_arr_emerald)"/>'
        '<line x1="508" y1="574" x2="508" y2="607" stroke="#94a3b8" stroke-width="1.6" marker-end="url(#act_arr_slate)"/>'
        f'<text x="498" y="596" text-anchor="end" font-family="{MONO_FONT}" font-size="9" fill="#94a3b8">[0건]</text>'
        '<line x1="538" y1="548" x2="578" y2="548" stroke="#34d399" stroke-width="1.8" marker-end="url(#act_arr_emerald)"/>'
        f'<text x="558" y="539" text-anchor="middle" font-family="{MONO_FONT}" font-size="9" fill="#34d399">[YES]</text>'
        '<line x1="744" y1="548" x2="770" y2="548" stroke="#34d399" stroke-width="1.8" marker-end="url(#act_arr_emerald)"/>'
        '<line x1="968" y1="548" x2="994" y2="548" stroke="#34d399" stroke-width="1.8" marker-end="url(#act_arr_emerald)"/>'
        '<line x1="1132" y1="548" x2="1139" y2="548" stroke="#34d399" stroke-width="1.8" marker-end="url(#act_arr_emerald)"/>'
        "</g>"
    )
    return _svg_wrap(1200, 680, "act", "".join(parts))


def _svg_state_box(
    x: int,
    y: int,
    w: int,
    h: int,
    name: str,
    subtitle: str,
    border: str,
    hdr_fill: str,
    lines: list[str],
) -> str:
    parts = [
        "<g>",
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="url(#stm_panel)" stroke="{border}" stroke-width="1.6"/>',
        f'<rect x="{x}" y="{y}" width="{w}" height="42" rx="12" fill="{hdr_fill}" stroke="{border}" stroke-width="1"/>',
        f'<text x="{x + w / 2:.1f}" y="{y + 19}" text-anchor="middle" font-family="{SANS_FONT}" font-size="12.5" font-weight="700" fill="#e2e8f0">{_esc(name)}</text>',
        f'<text x="{x + w / 2:.1f}" y="{y + 34}" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="{border}">{_esc(subtitle)}</text>',
        f'<line x1="{x}" y1="{y + 42}" x2="{x + w}" y2="{y + 42}" stroke="{border}" stroke-width="1"/>',
    ]
    cy = y + 61
    for line in lines:
        parts.append(
            f'<text x="{x + 12}" y="{cy}" font-family="{MONO_FONT}" font-size="9.5" fill="#cbd5e1">{_esc(line)}</text>'
        )
        cy += 19
    parts.append("</g>")
    return "".join(parts)


def _render_svg_03_state_machine(inv: dict[str, Any]) -> str:
    badge = _inventory_badge_text(inv)

    parts: list[str] = [
        _svg_uml_frame(
            1200,
            560,
            "stm",
            "RulePromotion_90dDedup_And_Proposals",
            badge,
            pentagon_w=390,
        )
    ]

    parts.append(
        "<g>"
        '<circle cx="58" cy="264" r="10" fill="#38bdf8"/>'
        '<line x1="68" y1="264" x2="104" y2="264" stroke="#38bdf8" stroke-width="2" marker-end="url(#stm_arr_cyan)"/>'
        "</g>"
    )

    parts.append(
        _svg_state_box(
            108,
            188,
            248,
            152,
            "RawEventCaptured",
            "(policy.toml · redact() · events.db)",
            "#38bdf8",
            "#0f2338",
            [
                "entry / redact() + project_id()",
                "do / dedup(session_id, git_branch)",
                "do / 90d project_spread window",
                "exit / evaluate stack & spread",
            ],
        )
    )

    parts.append(
        _svg_state_box(
            474,
            72,
            262,
            116,
            "IgnoredSingleHit",
            "(0 Tokens · Anti-Noise Filter)",
            "#94a3b8",
            "#141c2c",
            [
                "entry / keep open (no LLM call)",
                "do / await 90d sliding TTL",
                "exit / curation_state = 'expired'",
            ],
        )
    )

    parts.append(
        "<g>"
        '<line x1="736" y1="130" x2="836" y2="130" stroke="#94a3b8" stroke-width="1.8" marker-end="url(#stm_arr_slate)"/>'
        f'<text x="786" y="121" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#94a3b8">[90d TTL]</text>'
        '<circle cx="852" cy="130" r="12" fill="none" stroke="#94a3b8" stroke-width="1.8"/>'
        '<circle cx="852" cy="130" r="6.5" fill="#94a3b8"/>'
        f'<text x="872" y="134" font-family="{MONO_FONT}" font-size="11" font-weight="600" fill="#94a3b8">Expired</text>'
        "</g>"
    )

    parts.append(
        _svg_state_box(
            474,
            214,
            296,
            136,
            "SoftRuleStaged",
            "(auto-*.md + global/rules/index.md)",
            "#818cf8",
            "#181c3a",
            [
                "entry / scope + Bad/Good + delete_cond",
                "do / paperthin ssotize 중복 단일화",
                "do / stage PR on curate/* branch",
                "exit / os-review -> rebuild index.md",
            ],
        )
    )

    parts.append(
        _svg_state_box(
            876,
            214,
            246,
            136,
            "PurgedByDocRotGC",
            "(Doc Rot Garbage Collection)",
            "#fb7185",
            "#2a1420",
            [
                "entry / match pkg/path delete_cond",
                "do / 노후 제약 자동 삭제",
                "do / 추론 자유도 복구",
                "exit / prune registry + index.md",
            ],
        )
    )

    parts.append(
        "<g>"
        '<line x1="1122" y1="282" x2="1141" y2="282" stroke="#fb7185" stroke-width="1.8" marker-end="url(#stm_arr_rose)"/>'
        '<circle cx="1156" cy="282" r="11" fill="none" stroke="#fb7185" stroke-width="1.8"/>'
        '<circle cx="1156" cy="282" r="6" fill="#fb7185"/>'
        "</g>"
    )

    parts.append(
        _svg_state_box(
            474,
            384,
            352,
            136,
            "HardGateOrProposal",
            "(Stack-Branched: AST .py | proposals/*.md)",
            "#34d399",
            "#0d2621",
            [
                "entry / Python -> gates/detectors/auto_*.py",
                "do / Non-Py -> gates/proposals/<id>-<slug>.md",
                "do / retire superseded Python Soft Rule",
                "exit / rule_registry + pre-commit / PR spec",
            ],
        )
    )

    parts.append(
        "<g>"
        '<rect x="876" y="388" width="286" height="128" rx="10" fill="#0b1324" stroke="#1e293b" stroke-width="1.3"/>'
        f'<text x="892" y="411" font-family="{SANS_FONT}" font-size="11.5" font-weight="700" fill="#38bdf8">'
        f'{_esc("v2.6 Zero-Lock-In & Proxy Invariants")}'
        "</text>"
        f'<text x="892" y="434" font-family="{MONO_FONT}" font-size="9.5" fill="#cbd5e1">• redact() + policy.toml pre-DB</text>'
        f'<text x="892" y="454" font-family="{MONO_FONT}" font-size="9.5" fill="#cbd5e1">• project_id unifies worktrees</text>'
        f'<text x="892" y="474" font-family="{MONO_FONT}" font-size="9.5" fill="#cbd5e1">• Stack: Python AST / proposals</text>'
        f'<text x="892" y="494" font-family="{MONO_FONT}" font-size="9.5" fill="#34d399">{_esc("• --adopt (0B) · 500/800 proxy tok")}</text>'
        "</g>"
    )

    parts.append(
        "<g>"
        '<path d="M 356 220 L 400 220 L 400 130 L 470 130" fill="none" stroke="#94a3b8" stroke-width="1.8" marker-end="url(#stm_arr_slate)"/>'
        '<rect x="364" y="102" width="102" height="20" rx="4" fill="#070b14" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="415" y="116" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#cbd5e1">① [hits == 1]</text>'
        '<line x1="356" y1="274" x2="470" y2="274" stroke="#818cf8" stroke-width="2" marker-end="url(#stm_arr_indigo)"/>'
        '<rect x="364" y="248" width="102" height="20" rx="4" fill="#070b14" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="415" y="262" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#818cf8">② [hits == 2]</text>'
        '<path d="M 356 318 L 400 318 L 400 452 L 470 452" fill="none" stroke="#34d399" stroke-width="2" marker-end="url(#stm_arr_emerald)"/>'
        '<rect x="266" y="424" width="194" height="22" rx="4" fill="#070b14" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="363" y="439" text-anchor="middle" font-family="{MONO_FONT}" font-size="9.5" fill="#34d399">{_esc("③ [hits >= 3 || invariant]")}</text>'
        '<line x1="770" y1="282" x2="872" y2="282" stroke="#fb7185" stroke-width="2" marker-end="url(#stm_arr_rose)"/>'
        '<rect x="774" y="250" width="96" height="26" rx="4" fill="#070b14" stroke="#1e293b" stroke-width="1"/>'
        f'<text x="822" y="262" text-anchor="middle" font-family="{MONO_FONT}" font-size="8.5" fill="#fb7185">④ [pkg/path</text>'
        f'<text x="822" y="273" text-anchor="middle" font-family="{MONO_FONT}" font-size="8.5" fill="#fb7185">delete_cond]</text>'
        '<line x1="622" y1="350" x2="622" y2="380" stroke="#34d399" stroke-width="1.6" stroke-dasharray="4,3" marker-end="url(#stm_arr_emerald)"/>'
        f'<text x="630" y="370" font-family="{MONO_FONT}" font-size="9" fill="#34d399">[3rd hit escalate]</text>'
        "</g>"
    )
    return _svg_wrap(1200, 560, "stm", "".join(parts))


def render_svgs(inv: dict[str, Any]) -> dict[str, str]:
    """Generate all 4 pure SVG 1.1 architectural blueprint diagrams."""
    return {
        "00-architecture-overview.svg": _render_svg_00_overview(inv),
        "01-uml-composite-structure.svg": _render_svg_01_composite(inv),
        "02-uml-activity-swimlane.svg": _render_svg_02_activity(inv),
        "03-uml-state-machine.svg": _render_svg_03_state_machine(inv),
    }


# ---------------------------------------------------------------------------
# Self-Contained Interactive HTML5 Dashboard (ZERO external URLs)
# ---------------------------------------------------------------------------


def _safe_inline_json(obj: Any) -> str:
    """Serialize JSON safely for inline <script> with ZERO raw http(s):// strings."""
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "\\u003c!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
        .replace("http://", "http:\\u002f\\u002f")
        .replace("https://", "https:\\u002f\\u002f")
    )


def _inline_uml_cmp_svg(inv: dict[str, Any]) -> str:
    c = inv["counts"]
    r_tok = c["router_tokens"]
    r_warn = c.get("router_warn_limit", DEFAULT_ROUTER_WARN_LIMIT)
    r_hard = c.get("router_hard_limit", c.get("router_limit", DEFAULT_ROUTER_HARD_LIMIT))
    n_props = c.get("proposals", 0)
    n_tests = c.get("tests", 0)
    n_idx = c.get("rules_index_entries", 0)
    return f"""<svg class="uml-svg" viewBox="0 0 1160 520" role="img" aria-label="UML 2.5 Composite Structure">
  <defs>
    <marker id="d_arr_c" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#38bdf8"/></marker>
    <marker id="d_arr_c_rev" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M9 1 L0 5 L9 9z" fill="#38bdf8"/></marker>
    <marker id="d_arr_i" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#818cf8"/></marker>
    <marker id="d_arr_e" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#34d399"/></marker>
    <marker id="d_arr_a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#fbbf24"/></marker>
    <marker id="d_arr_r" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#fb7185"/></marker>
  </defs>
  <rect x="8" y="8" width="1144" height="504" rx="10" fill="none" stroke="#1e293b" stroke-width="1.4"/>
  <polygon points="8,8 370,8 370,28 356,42 8,42" fill="#111c33" stroke="#38bdf8" stroke-width="1.2"/>
  <text x="20" y="29" class="mono" font-size="11.5" fill="#e2e8f0"><tspan fill="#38bdf8" font-weight="700">cmp</tspan> PersonalEngineeringOS_v26_ZeroLockIn</text>

  <rect x="24" y="60" width="320" height="364" rx="8" fill="#0d1526" stroke="#38bdf8" stroke-width="1.5"/>
  <text x="184" y="79" text-anchor="middle" class="mono" font-size="10" fill="#38bdf8">&laquo;system&raquo;</text>
  <text x="184" y="96" text-anchor="middle" font-size="12.5" font-weight="700" fill="#e2e8f0">Tier 1: Host &amp; ~/my-engineering-os</text>
  <g class="uml-node" data-node-id="cmp-rules">
    <rect x="38" y="108" width="292" height="41" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="50" y="125" class="mono" font-size="10" fill="#e2e8f0">rules [{c['rules']}] + rules/index.md [{n_idx}]</text>
    <text x="50" y="141" class="mono" font-size="9" fill="#94a3b8">On-demand retrieval (&lt;=25 / &lt;=350t)</text>
  </g>
  <g class="uml-node" data-node-id="cmp-policy">
    <rect x="38" y="156" width="292" height="41" rx="6" fill="#0a1222" stroke="#38bdf8" stroke-width="1.2"/>
    <text x="50" y="173" class="mono" font-size="10" fill="#38bdf8">policy.toml (Host-Only Authority)</text>
    <text x="50" y="189" class="mono" font-size="9" fill="#94a3b8">exclusions · 500/800/1200 · --adopt</text>
  </g>
  <g class="uml-node" data-node-id="cmp-skills">
    <rect x="38" y="204" width="292" height="41" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="50" y="221" class="mono" font-size="10" fill="#e2e8f0">skills : global/skills/* [{c['skills']}]</text>
    <text x="50" y="237" class="mono" font-size="9" fill="#94a3b8">01..{c['skills']:02d} control skills (symlinked)</text>
  </g>
  <g class="uml-node" data-node-id="cmp-ledger">
    <rect x="38" y="252" width="292" height="41" rx="6" fill="#0a1222" stroke="#fbbf24" stroke-width="1.2"/>
    <text x="50" y="269" class="mono" font-size="10" fill="#fbbf24">ledger : state/schema.sql (WAL)</text>
    <text x="50" y="285" class="mono" font-size="9" fill="#94a3b8">redact() + project_id + spread</text>
  </g>
  <g class="uml-node" data-node-id="cmp-renderer">
    <rect x="38" y="300" width="292" height="41" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="50" y="317" class="mono" font-size="10" fill="#e2e8f0">renderer : os-render-docs [{n_tests} tests]</text>
    <text x="50" y="333" class="mono" font-size="9" fill="#94a3b8">SVG + Dashboard HTML + README</text>
  </g>
  <g class="uml-node" data-node-id="cmp-gates">
    <rect x="38" y="348" width="142" height="44" rx="6" fill="#0a1222" stroke="#34d399" stroke-width="1.2"/>
    <text x="48" y="366" class="mono" font-size="9.5" fill="#34d399">AST [{c['gates']}]</text>
    <text x="48" y="382" class="mono" font-size="8.8" fill="#94a3b8">detectors/*.py</text>
  </g>
  <g class="uml-node" data-node-id="cmp-proposals">
    <rect x="188" y="348" width="142" height="44" rx="6" fill="#0a1222" stroke="#818cf8" stroke-width="1.2"/>
    <text x="198" y="366" class="mono" font-size="9.5" fill="#818cf8">Proposals [{n_props}]</text>
    <text x="198" y="382" class="mono" font-size="8.8" fill="#94a3b8">proposals/*.md</text>
  </g>
  <g class="uml-node" data-node-id="cmp-port-symlink">
    <rect x="337" y="122" width="14" height="14" fill="#070b14" stroke="#38bdf8" stroke-width="1.6"/>
    <text x="330" y="116" text-anchor="end" class="mono" font-size="9" fill="#38bdf8">p_symlink</text>
  </g>
  <g class="uml-node" data-node-id="cmp-port-wal">
    <rect x="337" y="266" width="14" height="14" fill="#070b14" stroke="#fbbf24" stroke-width="1.6"/>
    <text x="330" y="260" text-anchor="end" class="mono" font-size="9" fill="#fbbf24">p_wal_append</text>
  </g>
  <g class="uml-node" data-node-id="cmp-port-gate">
    <rect x="177" y="417" width="14" height="14" fill="#070b14" stroke="#fb7185" stroke-width="1.6"/>
    <text x="197" y="414" class="mono" font-size="9" fill="#fb7185">p_hard_gate</text>
  </g>

  <rect x="424" y="60" width="312" height="364" rx="8" fill="#0d1526" stroke="#818cf8" stroke-width="1.5"/>
  <text x="580" y="77" text-anchor="middle" class="mono" font-size="9.5" fill="#818cf8">&laquo;runtime&raquo;</text>
  <text x="580" y="93" text-anchor="middle" font-size="12" font-weight="700" fill="#e2e8f0">Multi-Agent CLI Runtime</text>
  <text x="580" y="106" text-anchor="middle" class="mono" font-size="9" fill="#cbd5e1">(claude | codex | omp | agy)</text>
  <g class="uml-node" data-node-id="cmp-sync">
    <rect x="438" y="112" width="284" height="44" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="450" y="131" class="mono" font-size="10.2" fill="#38bdf8">os-sync-agents (+ policy + index)</text>
    <text x="450" y="147" class="mono" font-size="9.2" fill="#94a3b8">global-base + rules-index.md</text>
  </g>
  <g class="uml-node" data-node-id="cmp-omp">
    <rect x="438" y="164" width="284" height="44" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="450" y="183" class="mono" font-size="10.2" fill="#34d399">adapters/oh-my-pi/os-capture-ext.ts</text>
    <text x="450" y="199" class="mono" font-size="9.2" fill="#94a3b8">skip OS_RUN_ACTIVE / BOT_DAEMON</text>
  </g>
  <g class="uml-node" data-node-id="cmp-capture">
    <rect x="438" y="216" width="284" height="44" rx="6" fill="#0a1222" stroke="#fbbf24" stroke-width="1.2"/>
    <text x="450" y="235" class="mono" font-size="10.2" fill="#fbbf24">bin/os-capture (Fail-Open Sink)</text>
    <text x="450" y="251" class="mono" font-size="9.2" fill="#94a3b8">redact() + project_id + exit 0</text>
  </g>
  <g class="uml-node" data-node-id="cmp-osrun">
    <rect x="438" y="268" width="284" height="44" rx="6" fill="#0a1222" stroke="#38bdf8" stroke-width="1.2"/>
    <text x="450" y="287" class="mono" font-size="10.2" fill="#38bdf8">bin/os-run (OS_RUN_ACTIVE=1)</text>
    <text x="450" y="303" class="mono" font-size="9.2" fill="#94a3b8">policy.toml filter + exact rc</text>
  </g>
  <g class="uml-node" data-node-id="cmp-common">
    <rect x="438" y="320" width="284" height="44" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="450" y="339" class="mono" font-size="10.2" fill="#e2e8f0">lib/common.py (Stdlib Core)</text>
    <text x="450" y="355" class="mono" font-size="9.2" fill="#94a3b8">policy · redact · proxy-v2 · WAL</text>
  </g>
  <rect x="417" y="122" width="14" height="14" fill="#070b14" stroke="#38bdf8" stroke-width="1.6"/>
  <rect x="417" y="266" width="14" height="14" fill="#070b14" stroke="#fbbf24" stroke-width="1.6"/>
  <g class="uml-node" data-node-id="cmp-port-router">
    <rect x="729" y="122" width="14" height="14" fill="#070b14" stroke="#818cf8" stroke-width="1.6"/>
    <text x="722" y="116" text-anchor="end" class="mono" font-size="9" fill="#818cf8">p_router</text>
  </g>
  <g class="uml-node" data-node-id="cmp-port-osrun">
    <rect x="729" y="284" width="14" height="14" fill="#070b14" stroke="#38bdf8" stroke-width="1.6"/>
    <text x="722" y="278" text-anchor="end" class="mono" font-size="9" fill="#38bdf8">p_os_run</text>
  </g>

  <rect x="816" y="60" width="320" height="364" rx="8" fill="#0d1526" stroke="#34d399" stroke-width="1.5"/>
  <text x="976" y="80" text-anchor="middle" class="mono" font-size="10" fill="#34d399">&laquo;system&raquo;</text>
  <text x="976" y="98" text-anchor="middle" font-size="12" font-weight="700" fill="#e2e8f0">Tier 2: Standalone &amp; Curation WT</text>
  <g class="uml-node" data-node-id="cmp-router">
    <rect x="830" y="112" width="292" height="44" rx="6" fill="#0a1222" stroke="#818cf8" stroke-width="1.2"/>
    <text x="842" y="131" class="mono" font-size="10.2" fill="#e2e8f0">AGENTS.router.md ({r_tok}t · {r_warn}/{r_hard})</text>
    <text x="842" y="147" class="mono" font-size="9.2" fill="#94a3b8">standalone · 0 os-run · 0 fenced</text>
  </g>
  <g class="uml-node" data-node-id="cmp-invariants">
    <rect x="830" y="164" width="292" height="44" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="842" y="183" class="mono" font-size="10.2" fill="#e2e8f0">templates/INVARIANTS.template.md</text>
    <text x="842" y="199" class="mono" font-size="9.2" fill="#94a3b8">standalone contract + opt .envrc</text>
  </g>
  <g class="uml-node" data-node-id="cmp-init">
    <rect x="830" y="216" width="292" height="44" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="842" y="235" class="mono" font-size="10.2" fill="#e2e8f0">os-init-project --adopt (0B)</text>
    <text x="842" y="251" class="mono" font-size="9.2" fill="#94a3b8">policy.toml + opt staged hook</text>
  </g>
  <g class="uml-node" data-node-id="cmp-curate">
    <rect x="830" y="268" width="292" height="44" rx="6" fill="#0a1222" stroke="#34d399" stroke-width="1.2"/>
    <text x="842" y="287" class="mono" font-size="10.2" fill="#34d399">bin/os-curate (/tmp Worktree)</text>
    <text x="842" y="303" class="mono" font-size="9.2" fill="#94a3b8">Python AST | Non-Py proposals</text>
  </g>
  <g class="uml-node" data-node-id="cmp-review">
    <rect x="830" y="320" width="292" height="44" rx="6" fill="#0a1222" stroke="#1e293b" stroke-width="1.2"/>
    <text x="842" y="339" class="mono" font-size="10.2" fill="#e2e8f0">bin/os-review (Morning PR Gate)</text>
    <text x="842" y="355" class="mono" font-size="9.2" fill="#94a3b8">apply -&gt; rebuild rules/index.md</text>
  </g>
  <rect x="809" y="122" width="14" height="14" fill="#070b14" stroke="#818cf8" stroke-width="1.6"/>
  <rect x="809" y="284" width="14" height="14" fill="#070b14" stroke="#38bdf8" stroke-width="1.6"/>
  <g class="uml-node" data-node-id="cmp-port-wt">
    <rect x="896" y="417" width="14" height="14" fill="#070b14" stroke="#34d399" stroke-width="1.6"/>
    <text x="890" y="414" text-anchor="end" class="mono" font-size="9" fill="#34d399">p_worktree_iso</text>
  </g>
  <rect x="1046" y="417" width="14" height="14" fill="#070b14" stroke="#fb7185" stroke-width="1.6"/>

  <line class="uml-flow" x1="351" y1="129" x2="414" y2="129" stroke="#38bdf8" stroke-width="2" marker-start="url(#d_arr_c_rev)" marker-end="url(#d_arr_c)"/>
  <line class="uml-flow" x1="417" y1="273" x2="354" y2="273" stroke="#fbbf24" stroke-width="2" marker-end="url(#d_arr_a)"/>
  <line class="uml-flow" x1="743" y1="129" x2="806" y2="129" stroke="#818cf8" stroke-width="2" marker-end="url(#d_arr_i)"/>
  <line class="uml-flow" x1="746" y1="291" x2="806" y2="291" stroke="#38bdf8" stroke-width="2" marker-start="url(#d_arr_c_rev)" marker-end="url(#d_arr_c)"/>
  <path class="uml-flow" d="M 903 431 L 903 462 L 240 462 L 240 427" fill="none" stroke="#34d399" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#d_arr_e)"/>
  <text x="572" y="456" text-anchor="middle" class="mono" font-size="9.2" fill="#34d399">&laquo;worktree isolation&raquo; /tmp/os-curate -&gt; AST / proposals -&gt; index.md -&gt; main</text>
  <path class="uml-flow" d="M 184 431 L 184 490 L 1053 490 L 1053 434" fill="none" stroke="#fb7185" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#d_arr_r)"/>
  <text x="618" y="484" text-anchor="middle" class="mono" font-size="9.2" fill="#fb7185">&laquo;hard gate&raquo; AST detectors + staged-blob check-router-budget (500/800 proxy tok)</text>
</svg>"""


def _inline_uml_act_svg() -> str:
    return r"""<svg class="uml-svg" viewBox="0 0 1160 560" role="img" aria-label="UML 2.5 Activity Diagram">
  <defs>
    <marker id="a_arr_c" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#38bdf8"/></marker>
    <marker id="a_arr_i" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#818cf8"/></marker>
    <marker id="a_arr_e" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#34d399"/></marker>
    <marker id="a_arr_a" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#fbbf24"/></marker>
    <marker id="a_arr_r" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#fb7185"/></marker>
  </defs>
  <rect x="8" y="8" width="1144" height="544" rx="10" fill="none" stroke="#1e293b" stroke-width="1.4"/>
  <polygon points="8,8 408,8 408,28 394,42 8,42" fill="#111c33" stroke="#38bdf8" stroke-width="1.2"/>
  <text x="20" y="29" class="mono" font-size="11.5" fill="#e2e8f0"><tspan fill="#38bdf8" font-weight="700">act</tspan> DaySession_Capture_And_NightlyCuration</text>

  <rect x="20" y="56" width="1120" height="114" fill="#0b1628" stroke="#1e293b"/><rect x="20" y="56" width="158" height="114" fill="#0f172a" stroke="#1e293b"/><text x="99" y="109" text-anchor="middle" font-size="11.5" font-weight="700" fill="#38bdf8">1. Developer</text><text x="99" y="126" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">통제자</text>
  <rect x="20" y="170" width="1120" height="118" fill="#0e1428" stroke="#1e293b"/><rect x="20" y="170" width="158" height="118" fill="#0f172a" stroke="#1e293b"/><text x="99" y="225" text-anchor="middle" font-size="11.5" font-weight="700" fill="#818cf8">2. 4-Agent CLI</text><text x="99" y="242" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">Passive / os-run</text>
  <rect x="20" y="288" width="1120" height="118" fill="#121726" stroke="#1e293b"/><rect x="20" y="288" width="158" height="118" fill="#0f172a" stroke="#1e293b"/><text x="99" y="343" text-anchor="middle" font-size="11.5" font-weight="700" fill="#fbbf24">3. Policy &amp; WAL</text><text x="99" y="360" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">policy.toml + redact</text>
  <rect x="20" y="406" width="1120" height="134" fill="#0b1b1d" stroke="#1e293b"/><rect x="20" y="406" width="158" height="134" fill="#0f172a" stroke="#1e293b"/><text x="99" y="468" text-anchor="middle" font-size="11.5" font-weight="700" fill="#34d399">4. Nightly Batch</text><text x="99" y="485" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">Stack-Branched /tmp</text>

  <circle cx="204" cy="113" r="9" fill="#38bdf8"/>
  <g class="uml-node" data-node-id="act-research"><rect x="234" y="86" width="160" height="54" rx="10" fill="#0f172a" stroke="#38bdf8" stroke-width="1.5"/><text x="314" y="109" text-anchor="middle" font-size="11.5" font-weight="700" fill="#e2e8f0">⑤ Research</text><text x="314" y="127" text-anchor="middle" class="mono" font-size="9.2" fill="#94a3b8">05-research + index.md</text></g>
  <g class="uml-node" data-node-id="act-plan"><rect x="430" y="86" width="184" height="54" rx="10" fill="#0f172a" stroke="#38bdf8" stroke-width="1.5"/><text x="522" y="109" text-anchor="middle" font-size="11.5" font-weight="700" fill="#e2e8f0">① Plan &amp; ② Test 승인</text><text x="522" y="127" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">01-plan + 02-test-first</text></g>
  <g class="uml-node" data-node-id="act-impact"><rect x="734" y="86" width="184" height="54" rx="10" fill="#0f172a" stroke="#38bdf8" stroke-width="1.5"/><text x="826" y="109" text-anchor="middle" font-size="11.5" font-weight="700" fill="#e2e8f0">④ Impact &amp; ⑥ Walkthrough</text><text x="826" y="127" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">04-impact + 06-walkthrough</text></g>
  <g class="uml-node" data-node-id="act-handoff"><rect x="952" y="86" width="166" height="54" rx="10" fill="#0f172a" stroke="#34d399" stroke-width="1.5"/><text x="1035" y="109" text-anchor="middle" font-size="11.5" font-weight="700" fill="#34d399">⑦ re0-git Handoff</text><text x="1035" y="127" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">07-re0-handoff</text></g>

  <g class="uml-node" data-node-id="act-atomic"><rect x="430" y="202" width="184" height="54" rx="10" fill="#0f172a" stroke="#818cf8" stroke-width="1.5"/><text x="522" y="225" text-anchor="middle" font-size="11.5" font-weight="700" fill="#e2e8f0">③ 소단위 구현 (&lt;200줄)</text><text x="522" y="243" text-anchor="middle" class="mono" font-size="9.2" fill="#94a3b8">03-atomic + rules/index.md</text></g>
  <g class="uml-node" data-node-id="act-gate"><polygon points="698,203 726,229 698,255 670,229" fill="#0f172a" stroke="#fbbf24" stroke-width="1.8"/><text x="698" y="233" text-anchor="middle" class="mono" font-size="9.5" font-weight="700" fill="#fbbf24">Gate?</text><text x="698" y="195" text-anchor="middle" class="mono" font-size="9" fill="#fbbf24">Gate / policy 통과?</text></g>

  <g class="uml-node" data-node-id="act-capture"><rect x="430" y="320" width="210" height="54" rx="10" fill="#0f172a" stroke="#fb7185" stroke-width="1.5"/><text x="535" y="343" text-anchor="middle" font-size="11.5" font-weight="700" fill="#fb7185">policy.toml + redact()</text><text x="535" y="361" text-anchor="middle" class="mono" font-size="9.2" fill="#94a3b8">skip daemon · mask · exit 0</text></g>
  <g class="uml-node" data-node-id="act-dedup"><rect x="680" y="320" width="210" height="54" rx="10" fill="#0f172a" stroke="#fbbf24" stroke-width="1.5"/><text x="785" y="343" text-anchor="middle" font-size="11.5" font-weight="700" fill="#fbbf24">90d Dedup + project_id</text><text x="785" y="361" text-anchor="middle" class="mono" font-size="9.2" fill="#94a3b8">git-common-dir + (sess, br)</text></g>
  <g class="uml-node" data-node-id="act-precommit"><rect x="930" y="320" width="188" height="54" rx="10" fill="#0f172a" stroke="#38bdf8" stroke-width="1.3"/><text x="1024" y="343" text-anchor="middle" font-size="11.5" font-weight="700" fill="#38bdf8">Staged Hook &amp; Live</text><text x="1024" y="361" text-anchor="middle" class="mono" font-size="9.2" fill="#94a3b8">git show :AGENTS.md + docs</text></g>

  <g class="uml-node" data-node-id="act-scheduler"><circle cx="212" cy="466" r="13" fill="#0f172a" stroke="#34d399" stroke-width="1.6"/><text x="212" y="494" text-anchor="middle" class="mono" font-size="9" fill="#34d399">04:00</text></g>
  <g class="uml-node" data-node-id="act-stage1"><rect x="248" y="439" width="164" height="54" rx="10" fill="#0f172a" stroke="#34d399" stroke-width="1.5"/><text x="330" y="462" text-anchor="middle" font-size="11.5" font-weight="700" fill="#e2e8f0">Stage 1: 0-Tok 스캔</text><text x="330" y="480" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">후보 + Doc Rot GC</text></g>
  <polygon points="476,440 504,466 476,492 448,466" fill="#0f172a" stroke="#34d399" stroke-width="1.8"/><text x="476" y="470" text-anchor="middle" class="mono" font-size="9" font-weight="700" fill="#34d399">후보?</text>
  <circle cx="476" cy="522" r="9" fill="none" stroke="#94a3b8" stroke-width="1.5"/><circle cx="476" cy="522" r="5" fill="#94a3b8"/><text x="492" y="526" class="mono" font-size="9" fill="#94a3b8">0건 종료</text>
  <g class="uml-node" data-node-id="act-worktree"><rect x="548" y="439" width="162" height="54" rx="10" fill="#0f172a" stroke="#34d399" stroke-width="1.5"/><text x="629" y="462" text-anchor="middle" font-size="11.5" font-weight="700" fill="#e2e8f0">/tmp Worktree 생성</text><text x="629" y="480" text-anchor="middle" class="mono" font-size="9.5" fill="#94a3b8">curate/YYYY-MM-DD</text></g>
  <g class="uml-node" data-node-id="act-ssotize"><rect x="742" y="439" width="194" height="54" rx="10" fill="#0f172a" stroke="#818cf8" stroke-width="1.5"/><text x="839" y="462" text-anchor="middle" font-size="11" font-weight="700" fill="#e2e8f0">AST / proposals / docs</text><text x="839" y="480" text-anchor="middle" class="mono" font-size="9.2" fill="#94a3b8">stack-branched + index.md</text></g>
  <g class="uml-node" data-node-id="act-pr"><rect x="966" y="439" width="152" height="54" rx="10" fill="#0f172a" stroke="#34d399" stroke-width="1.5"/><text x="1042" y="462" text-anchor="middle" font-size="11" font-weight="700" fill="#34d399">Draft PR &amp; 병합</text><text x="1042" y="480" text-anchor="middle" class="mono" font-size="9.2" fill="#94a3b8">os-review apply + index</text></g>

  <line class="uml-flow" x1="213" y1="113" x2="230" y2="113" stroke="#38bdf8" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_c)"/>
  <line class="uml-flow" x1="394" y1="113" x2="426" y2="113" stroke="#38bdf8" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_c)"/>
  <line class="uml-flow" x1="522" y1="140" x2="522" y2="198" stroke="#818cf8" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_i)"/>
  <line class="uml-flow" x1="614" y1="229" x2="666" y2="229" stroke="#818cf8" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_i)"/>
  <path class="uml-flow" d="M 726 229 L 826 229 L 826 144" fill="none" stroke="#34d399" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_e)"/>
  <line class="uml-flow" x1="918" y1="113" x2="948" y2="113" stroke="#38bdf8" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_c)"/>
  <path class="uml-flow" d="M 698 255 L 698 302 L 535 302 L 535 316" fill="none" stroke="#fb7185" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_r)"/>
  <path class="uml-flow" d="M 430 347 L 408 347 L 408 229 L 426 229" fill="none" stroke="#fb7185" stroke-width="1.6" stroke-dasharray="5,3" marker-end="url(#a_arr_r)"/>
  <line class="uml-flow" x1="640" y1="347" x2="676" y2="347" stroke="#fbbf24" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_a)"/>
  <path class="uml-flow" d="M 785 374 L 785 396 L 330 396 L 330 435" fill="none" stroke="#fbbf24" stroke-width="1.6" stroke-dasharray="6,4" marker-end="url(#a_arr_a)"/>
  <line class="uml-flow" x1="225" y1="466" x2="244" y2="466" stroke="#34d399" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_e)"/>
  <line class="uml-flow" x1="412" y1="466" x2="444" y2="466" stroke="#34d399" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_e)"/>
  <line x1="476" y1="492" x2="476" y2="510" stroke="#94a3b8" stroke-width="1.5"/>
  <line class="uml-flow" x1="504" y1="466" x2="544" y2="466" stroke="#34d399" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_e)"/>
  <line class="uml-flow" x1="710" y1="466" x2="738" y2="466" stroke="#34d399" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_e)"/>
  <line class="uml-flow" x1="936" y1="466" x2="962" y2="466" stroke="#34d399" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#a_arr_e)"/>
</svg>"""


def _inline_uml_stm_svg() -> str:
    return r"""<svg class="uml-svg" viewBox="0 0 1160 490" role="img" aria-label="UML 2.5 State Machine">
  <defs>
    <marker id="s_arr_c" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#38bdf8"/></marker>
    <marker id="s_arr_i" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#818cf8"/></marker>
    <marker id="s_arr_e" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#34d399"/></marker>
    <marker id="s_arr_r" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#fb7185"/></marker>
    <marker id="s_arr_s" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 1 L9 5 L0 9z" fill="#94a3b8"/></marker>
  </defs>
  <rect x="8" y="8" width="1144" height="474" rx="10" fill="none" stroke="#1e293b" stroke-width="1.4"/>
  <polygon points="8,8 378,8 378,28 364,42 8,42" fill="#111c33" stroke="#38bdf8" stroke-width="1.2"/>
  <text x="20" y="29" class="mono" font-size="11.5" fill="#e2e8f0"><tspan fill="#38bdf8" font-weight="700">stm</tspan> RulePromotion_90dDedup_And_Proposals</text>

  <circle cx="48" cy="236" r="9" fill="#38bdf8"/>
  <line class="uml-flow" x1="57" y1="236" x2="90" y2="236" stroke="#38bdf8" stroke-width="2" stroke-dasharray="6,4" marker-end="url(#s_arr_c)"/>

  <g id="stm-raw" class="uml-node stm-state" data-node-id="stm-raw">
    <rect x="94" y="164" width="244" height="144" rx="12" fill="#0d1526" stroke="#38bdf8" stroke-width="1.6"/>
    <text x="216" y="187" text-anchor="middle" font-size="12.5" font-weight="700" fill="#e2e8f0">RawEventCaptured</text>
    <line x1="94" y1="198" x2="338" y2="198" stroke="#38bdf8" stroke-width="1"/>
    <text x="106" y="218" class="mono" font-size="9.2" fill="#cbd5e1">entry / redact() + project_id()</text>
    <text x="106" y="238" class="mono" font-size="9.2" fill="#cbd5e1">do / dedup(session, branch)</text>
    <text x="106" y="258" class="mono" font-size="9.2" fill="#cbd5e1">do / 90d project_spread window</text>
    <text x="106" y="278" class="mono" font-size="9.2" fill="#cbd5e1">exit / evaluate stack &amp; spread</text>
  </g>

  <g id="stm-ignored" class="uml-node stm-state" data-node-id="stm-ignored">
    <rect x="456" y="58" width="256" height="106" rx="12" fill="#0d1526" stroke="#94a3b8" stroke-width="1.6"/>
    <text x="584" y="81" text-anchor="middle" font-size="12.5" font-weight="700" fill="#e2e8f0">IgnoredSingleHit</text>
    <line x1="456" y1="92" x2="712" y2="92" stroke="#94a3b8" stroke-width="1"/>
    <text x="468" y="112" class="mono" font-size="9.5" fill="#cbd5e1">entry / 0 tokens spent</text>
    <text x="468" y="132" class="mono" font-size="9.5" fill="#cbd5e1">do / await 90d TTL expiry</text>
    <text x="468" y="152" class="mono" font-size="9.5" fill="#cbd5e1">exit / curation_state='expired'</text>
  </g>
  <g id="stm-expired" class="stm-state">
    <line id="edge-expired" class="uml-flow stm-edge" x1="712" y1="111" x2="808" y2="111" stroke="#94a3b8" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#s_arr_s)"/>
    <circle cx="824" cy="111" r="11" fill="none" stroke="#94a3b8" stroke-width="1.8"/><circle cx="824" cy="111" r="6" fill="#94a3b8"/>
    <text x="844" y="115" class="mono" font-size="11" fill="#94a3b8">Expired</text>
  </g>

  <g id="stm-soft" class="uml-node stm-state" data-node-id="stm-soft">
    <rect x="456" y="188" width="292" height="128" rx="12" fill="#0d1526" stroke="#818cf8" stroke-width="1.6"/>
    <text x="602" y="211" text-anchor="middle" font-size="12.5" font-weight="700" fill="#e2e8f0">SoftRuleStaged</text>
    <line x1="456" y1="222" x2="748" y2="222" stroke="#818cf8" stroke-width="1"/>
    <text x="468" y="242" class="mono" font-size="9.2" fill="#cbd5e1">entry / scope + Bad/Good + ttl</text>
    <text x="468" y="262" class="mono" font-size="9.2" fill="#cbd5e1">do / paperthin ssotize 단일화</text>
    <text x="468" y="282" class="mono" font-size="9.2" fill="#cbd5e1">do / stage global/rules/auto-*.md</text>
    <text x="468" y="302" class="mono" font-size="9.2" fill="#cbd5e1">exit / os-review -&gt; rebuild index</text>
  </g>

  <g id="stm-purged" class="uml-node stm-state" data-node-id="stm-purged">
    <rect x="854" y="188" width="246" height="128" rx="12" fill="#0d1526" stroke="#fb7185" stroke-width="1.6"/>
    <text x="977" y="211" text-anchor="middle" font-size="12.5" font-weight="700" fill="#fb7185">PurgedByDocRotGC</text>
    <line x1="854" y1="222" x2="1100" y2="222" stroke="#fb7185" stroke-width="1"/>
    <text x="866" y="242" class="mono" font-size="9.5" fill="#cbd5e1">entry / delete_cond 충족 감지</text>
    <text x="866" y="262" class="mono" font-size="9.5" fill="#cbd5e1">do / 노후 제약 자동 삭제</text>
    <text x="866" y="282" class="mono" font-size="9.5" fill="#cbd5e1">do / 추론 자유도 복구</text>
    <text x="866" y="302" class="mono" font-size="9.5" fill="#cbd5e1">exit / prune registry + index</text>
  </g>
  <circle cx="1132" cy="252" r="10" fill="none" stroke="#fb7185" stroke-width="1.8"/><circle cx="1132" cy="252" r="5.5" fill="#fb7185"/>
  <line id="edge-purged-end" class="stm-edge" x1="1100" y1="252" x2="1119" y2="252" stroke="#fb7185" stroke-width="1.8" marker-end="url(#s_arr_r)"/>

  <g id="stm-hard" class="uml-node stm-state" data-node-id="stm-hard">
    <rect x="456" y="344" width="352" height="122" rx="12" fill="#0d1526" stroke="#34d399" stroke-width="1.6"/>
    <text x="632" y="367" text-anchor="middle" font-size="12.5" font-weight="700" fill="#34d399">HardGateOrProposal</text>
    <line x1="456" y1="378" x2="808" y2="378" stroke="#34d399" stroke-width="1"/>
    <text x="468" y="398" class="mono" font-size="9.2" fill="#cbd5e1">entry / Python -&gt; gates/detectors/auto_*.py</text>
    <text x="468" y="418" class="mono" font-size="9.2" fill="#cbd5e1">do / Non-Py -&gt; gates/proposals/&lt;id&gt;-&lt;slug&gt;.md</text>
    <text x="468" y="438" class="mono" font-size="9.2" fill="#cbd5e1">exit / rule_registry + pre-commit / PR spec</text>
  </g>

  <path id="edge-hit1" class="uml-flow stm-edge" d="M 338 198 L 386 198 L 386 111 L 452 111" fill="none" stroke="#94a3b8" stroke-width="1.8" stroke-dasharray="6,4" marker-end="url(#s_arr_s)"/>
  <text x="394" y="102" class="mono" font-size="9.5" fill="#cbd5e1">① [hits == 1]</text>
  <line id="edge-hit2" class="uml-flow stm-edge" x1="338" y1="248" x2="452" y2="248" stroke="#818cf8" stroke-width="2" stroke-dasharray="6,4" marker-end="url(#s_arr_i)"/>
  <text x="395" y="239" text-anchor="middle" class="mono" font-size="9.5" fill="#818cf8">② [hits == 2]</text>
  <path id="edge-hit3" class="uml-flow stm-edge" d="M 338 286 L 386 286 L 386 406 L 452 406" fill="none" stroke="#34d399" stroke-width="2" stroke-dasharray="6,4" marker-end="url(#s_arr_e)"/>
  <text x="374" y="396" text-anchor="end" class="mono" font-size="9.5" fill="#34d399">③ [hits &gt;= 3 || invariant]</text>
  <line id="edge-gc" class="uml-flow stm-edge" x1="748" y1="252" x2="850" y2="252" stroke="#fb7185" stroke-width="2" stroke-dasharray="6,4" marker-end="url(#s_arr_r)"/>
  <text x="800" y="241" text-anchor="middle" class="mono" font-size="9" fill="#fb7185">④ [delete_cond]</text>
</svg>"""


_DASHBOARD_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>ArousOS v__VERSION__ — AI-Native Personal Engineering OS Blueprint</title>
<style>
:root {
  --bg: #070b14;
  --panel: #0f172a;
  --panel-alt: #111c33;
  --border: #1e293b;
  --border-hi: #334155;
  --cyan: #38bdf8;
  --indigo: #818cf8;
  --emerald: #34d399;
  --amber: #fbbf24;
  --rose: #fb7185;
  --text: #e2e8f0;
  --muted: #94a3b8;
  --subtle: #64748b;
  --sans: __SANS_FONT__;
  --mono: __MONO_FONT__;
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  color: var(--text);
  font-family: var(--sans);
  background-color: var(--bg);
  background-image:
    radial-gradient(circle at 12% 8%, rgba(56, 189, 248, 0.08), transparent 36%),
    radial-gradient(circle at 88% 12%, rgba(129, 140, 248, 0.08), transparent 34%),
    linear-gradient(rgba(56, 189, 248, 0.035) 1px, transparent 1px),
    linear-gradient(90deg, rgba(56, 189, 248, 0.035) 1px, transparent 1px);
  background-size: auto, auto, 28px 28px, 28px 28px;
  line-height: 1.5;
}
.mono { font-family: var(--mono); }
a { color: var(--cyan); text-decoration: none; }
a:hover { text-decoration: underline; }

.topnav {
  position: sticky;
  top: 0;
  z-index: 40;
  backdrop-filter: blur(12px);
  background: rgba(7, 11, 20, 0.88);
  border-bottom: 1px solid var(--border);
}
.topnav-inner {
  max-width: 1320px;
  margin: 0 auto;
  padding: 10px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 700;
  font-size: 15px;
}
.brand-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--cyan);
  box-shadow: 0 0 12px var(--cyan);
}
.nav-links {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.nav-links a {
  color: var(--muted);
  font-size: 12.5px;
  padding: 5px 10px;
  border-radius: 6px;
  border: 1px solid transparent;
}
.nav-links a:hover {
  color: var(--text);
  background: var(--panel);
  border-color: var(--border);
  text-decoration: none;
}
.nav-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}
.badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 999px;
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 600;
  border: 1px solid var(--border);
  background: var(--panel);
  color: var(--text);
}
.badge-cyan { border-color: rgba(56,189,248,.45); color: var(--cyan); background: rgba(56,189,248,.08); }
.badge-indigo { border-color: rgba(129,140,248,.45); color: var(--indigo); background: rgba(129,140,248,.08); }
.badge-emerald { border-color: rgba(52,211,153,.45); color: var(--emerald); background: rgba(52,211,153,.08); }
.badge-amber { border-color: rgba(251,191,36,.45); color: var(--amber); background: rgba(251,191,36,.08); }
.badge-rose { border-color: rgba(251,113,133,.45); color: var(--rose); background: rgba(251,113,133,.08); }

main {
  max-width: 1320px;
  margin: 0 auto;
  padding: 22px 20px 72px;
  display: flex;
  flex-direction: column;
  gap: 28px;
}
section {
  background: rgba(15, 23, 42, 0.86);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 22px;
  scroll-margin-top: 66px;
}
.sec-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}
.sec-head h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.01em;
}
.sec-sub {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--muted);
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(152px, 1fr));
  gap: 12px;
}
.kpi-card {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 13px 14px;
}
.kpi-label {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
  font-family: var(--mono);
}
.kpi-val {
  font-size: 22px;
  font-weight: 700;
  font-family: var(--mono);
  margin-top: 4px;
}
.kpi-hint {
  font-size: 11.5px;
  color: var(--subtle);
  margin-top: 3px;
}
.agent-dist {
  margin-top: 14px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px 14px;
}
.agent-dist-bar {
  display: flex;
  height: 10px;
  border-radius: 999px;
  overflow: hidden;
  background: #13203a;
  margin: 8px 0;
}
.agent-dist-legend {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--muted);
}

.evo-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 14px;
  margin-bottom: 18px;
}
.card {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px;
}
.card h3 {
  margin: 0 0 8px;
  font-size: 15px;
}
.card ul {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  color: var(--muted);
}
.card li { margin-bottom: 4px; }
.table-wrap { overflow-x: auto; }
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}
th, td {
  padding: 10px 12px;
  text-align: left;
  border-bottom: 1px solid var(--border);
}
th {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 11.5px;
  background: rgba(7, 11, 20, 0.7);
}

.uml-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.tab-group, .btn-group {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.btn {
  cursor: pointer;
  font-family: var(--mono);
  font-size: 12px;
  padding: 7px 12px;
  border-radius: 7px;
  border: 1px solid var(--border-hi);
  background: var(--bg);
  color: var(--text);
  transition: border-color .15s, background .15s, color .15s;
}
.btn:hover { border-color: var(--cyan); color: var(--cyan); }
.btn:disabled { opacity: 0.4; cursor: not-allowed; }
.btn.active {
  background: rgba(56, 189, 248, 0.14);
  border-color: var(--cyan);
  color: var(--cyan);
}
.btn-emerald { border-color: rgba(52,211,153,.5); color: var(--emerald); }
.btn-emerald:hover { background: rgba(52,211,153,.12); }
.btn-indigo { border-color: rgba(129,140,248,.5); color: var(--indigo); }
.btn-indigo:hover { background: rgba(129,140,248,.12); }

.uml-viewport {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: auto;
  padding: 12px;
  min-height: 430px;
}
.uml-stage {
  transform-origin: top left;
  transition: transform .15s ease;
}
.uml-panel { display: none; }
.uml-panel.active { display: block; }
.uml-svg { width: 100%; height: auto; display: block; }
.uml-node { cursor: pointer; transition: opacity .15s; }
.uml-node:hover rect, .uml-node:hover polygon { stroke: #38bdf8; stroke-width: 2.2; }
.uml-node.selected rect, .uml-node.selected polygon {
  stroke: #fbbf24;
  stroke-width: 2.6;
  filter: drop-shadow(0 0 8px rgba(251, 191, 36, 0.45));
}
.flow-animated .uml-flow {
  animation: umlDash 1.4s linear infinite;
}
@keyframes umlDash {
  to { stroke-dashoffset: -20; }
}
.stm-sim-bar {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  background: #0a1222;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.stm-trace {
  font-family: var(--mono);
  font-size: 12px;
  color: var(--muted);
}
.stm-state.sim-active rect {
  stroke: #fbbf24;
  stroke-width: 3;
  filter: drop-shadow(0 0 10px rgba(251,191,36,0.55));
}
.stm-state.sim-dim { opacity: 0.3; }
.stm-edge.sim-dim { opacity: 0.2; }
.stm-edge.sim-active { stroke-width: 3.2; }

.inspector-bar {
  margin-top: 12px;
  padding: 14px 16px;
  background: #0b1426;
  border: 1px solid rgba(56, 189, 248, 0.35);
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}
.inspector-info h4 { margin: 0 0 4px; font-size: 14px; }
.inspector-info p { margin: 0; font-size: 12.5px; color: var(--muted); }

.sim-layout {
  display: grid;
  grid-template-columns: minmax(280px, 1fr) minmax(320px, 1.3fr);
  gap: 16px;
}
@media (max-width: 860px) {
  .sim-layout { grid-template-columns: 1fr; }
}
.slider-row { margin-bottom: 14px; }
.slider-label {
  display: flex;
  justify-content: space-between;
  font-size: 12.5px;
  margin-bottom: 6px;
}
input[type="range"] {
  width: 100%;
  accent-color: var(--cyan);
  cursor: pointer;
}
.sim-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 10px;
}
.synergy-grid {
  margin-top: 16px;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 12px;
}

.ide-grid {
  display: grid;
  grid-template-columns: 310px 1fr;
  gap: 14px;
  min-height: 480px;
}
@media (max-width: 900px) {
  .ide-grid { grid-template-columns: 1fr; }
}
.tree-pane {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  max-height: 560px;
}
.tree-search {
  padding: 10px;
  border-bottom: 1px solid var(--border);
}
.input {
  width: 100%;
  background: var(--panel);
  color: var(--text);
  border: 1px solid var(--border-hi);
  border-radius: 7px;
  padding: 7px 10px;
  font-family: var(--mono);
  font-size: 12px;
}
.input:focus { outline: none; border-color: var(--cyan); }
.tree-list {
  overflow-y: auto;
  padding: 8px;
  flex: 1;
}
.tree-group-title {
  font-family: var(--mono);
  font-size: 10.5px;
  text-transform: uppercase;
  color: var(--subtle);
  padding: 8px 6px 4px;
}
.tree-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  width: 100%;
  text-align: left;
  background: transparent;
  border: 1px solid transparent;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 11.5px;
  padding: 6px 8px;
  border-radius: 6px;
  cursor: pointer;
}
.tree-item:hover { background: var(--panel); color: var(--text); }
.tree-item.active {
  background: rgba(56, 189, 248, 0.12);
  border-color: rgba(56, 189, 248, 0.45);
  color: var(--cyan);
}
.code-pane {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  max-height: 560px;
  overflow: hidden;
}
.code-head {
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  background: #0b1324;
}
.code-body {
  margin: 0;
  padding: 12px 0;
  overflow: auto;
  flex: 1;
  font-family: var(--mono);
  font-size: 12px;
  line-height: 1.55;
}
.code-line {
  display: flex;
  padding: 0 14px;
}
.code-line:hover { background: rgba(56, 189, 248, 0.05); }
.ln {
  width: 42px;
  flex-shrink: 0;
  user-select: none;
  color: var(--subtle);
  text-align: right;
  padding-right: 14px;
}
.lc { white-space: pre; color: #dbeafe; }
.tok-kw { color: #818cf8; font-weight: 600; }
.tok-cmt { color: #64748b; font-style: italic; }

.stepper {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.step-btn {
  cursor: pointer;
  text-align: left;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px;
  color: var(--text);
}
.step-btn.active {
  border-color: var(--cyan);
  background: rgba(56, 189, 248, 0.08);
}
.step-detail {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 18px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.prompt-filters {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.prompt-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(310px, 1fr));
  gap: 12px;
}
.prompt-card {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color .2s, box-shadow .2s;
}
.prompt-card.highlight {
  border-color: var(--amber);
  box-shadow: 0 0 0 2px rgba(251, 191, 36, 0.35);
}
.prompt-preview {
  background: #0b1324;
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 10px;
  font-family: var(--mono);
  font-size: 11.5px;
  color: #cbd5e1;
  max-height: 150px;
  overflow: auto;
  white-space: pre-wrap;
  margin: 0;
}

.toast {
  position: fixed;
  right: 22px;
  bottom: 22px;
  z-index: 90;
  background: #0f293a;
  color: #e0f2fe;
  border: 1px solid var(--cyan);
  border-radius: 8px;
  padding: 10px 14px;
  font-family: var(--mono);
  font-size: 12px;
  opacity: 0;
  transform: translateY(10px);
  pointer-events: none;
  transition: opacity .2s, transform .2s;
}
.toast.show { opacity: 1; transform: translateY(0); }
</style>
</head>
<body>

<header class="topnav">
  <div class="topnav-inner">
    <div class="brand">
      <span class="brand-dot"></span>
      <span>ArousOS v__VERSION__ Blueprint</span>
      <span class="badge badge-cyan">Zero-Lock-In</span>
      <span class="badge badge-indigo">~/my-engineering-os</span>
    </div>
    <nav class="nav-links">
      <a href="#telemetry">1. Telemetry</a>
      <a href="#evolution">2. Evolution &amp; Matrix</a>
      <a href="#uml-viewer">3. UML 2.5 Viewer</a>
      <a href="#load-simulator">4. Load Simulator</a>
      <a href="#code-inspector">5. 2-Tier Inspector</a>
      <a href="#prompt-deck">6. Ops &amp; Prompts</a>
    </nav>
    <div class="nav-meta">
      <span class="badge badge-indigo">Spec #__SPEC_HASH7__</span>
      <span id="live-status-pill" class="badge badge-amber">STATIC SNAPSHOT</span>
    </div>
  </div>
</header>

<main>
  <section id="telemetry">
    <div class="sec-head">
      <div>
        <h2>1. Real-Time Inventory &amp; Live SQLite Telemetry</h2>
        <p class="sec-sub">Disk-synced static repository snapshot merged with local <code>state/live_metrics.js</code> (host-only <code>policy.toml</code> authority, zero external requests).</p>
      </div>
      <div class="btn-group">
        <span class="badge __ROUTER_CLS__">Router Proxy: __ROUTER_TOKENS__ (__ROUTER_WARN_LIMIT__ warn / __ROUTER_HARD_LIMIT__ hard / __ROUTER_ABS_MAX__ max · __ROUTER_STATUS__)</span>
        <span class="badge badge-cyan">Source Files: __SOURCE_FILE_COUNT__</span>
      </div>
    </div>
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Global Rules</div><div class="kpi-val" style="color:var(--cyan)">__RULES_COUNT__</div><div class="kpi-hint">+ index.md (__RULES_INDEX_ENTRIES__ entries / __RULES_INDEX_TOKENS__ tok)</div></div>
      <div class="kpi-card"><div class="kpi-label">Control Skills</div><div class="kpi-val" style="color:var(--indigo)">__SKILLS_COUNT__</div><div class="kpi-hint">01-plan .. 09-capture</div></div>
      <div class="kpi-card"><div class="kpi-label">Hard Gates (AST)</div><div class="kpi-val" style="color:var(--emerald)">__GATES_COUNT__</div><div class="kpi-hint">gates/detectors/*.py</div></div>
      <div class="kpi-card"><div class="kpi-label">Gate Proposals</div><div class="kpi-val" style="color:var(--indigo)">__PROPOSALS_COUNT__</div><div class="kpi-hint">gates/proposals/*.md</div></div>
      <div class="kpi-card"><div class="kpi-label">Test Suite</div><div class="kpi-val" style="color:var(--cyan)">__TESTS_COUNT__</div><div class="kpi-hint">tests/*.py (stdlib)</div></div>
      <div class="kpi-card"><div class="kpi-label">Router Proxy</div><div class="kpi-val" style="color:var(--emerald)">__ROUTER_TOKENS__/__ROUTER_HARD_LIMIT__</div><div class="kpi-hint">warn __ROUTER_WARN_LIMIT__ · max __ROUTER_ABS_MAX__ · 0 fenced</div></div>
      <div class="kpi-card"><div class="kpi-label">Open Events (DB)</div><div id="kpi-open-events" class="kpi-val" style="color:var(--amber)">0</div><div class="kpi-hint">state/events.db (redacted)</div></div>
      <div class="kpi-card"><div class="kpi-label">90d Candidates</div><div id="kpi-candidates" class="kpi-val" style="color:var(--rose)">0</div><div class="kpi-hint">v_promotion_candidates</div></div>
      <div class="kpi-card"><div class="kpi-label">Active Rules (DB)</div><div id="kpi-active-rules" class="kpi-val" style="color:var(--cyan)">0</div><div class="kpi-hint">rule_registry (scoped)</div></div>
      <div class="kpi-card"><div class="kpi-label">Spec Hash</div><div class="kpi-val" style="color:var(--indigo)">#__SPEC_HASH7__</div><div class="kpi-hint">Deterministic SHA-256</div></div>
    </div>
    <div class="agent-dist">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <span class="mono" style="font-size:12px;font-weight:600">4-Agent Capture Distribution (<code>events.db</code> · <code>__TOKEN_ESTIMATOR__</code>)</span>
        <span id="metrics-updated-at" class="mono" style="font-size:11px;color:var(--subtle)">snapshot: offline</span>
      </div>
      <div id="agent-dist-bar" class="agent-dist-bar"></div>
      <div id="agent-dist-legend" class="agent-dist-legend"></div>
    </div>
  </section>

  <section id="evolution">
    <div class="sec-head">
      <div>
        <h2>2. Architecture Evolution (v1 &rarr; v2 &rarr; v2.5 &rarr; v2.6) &amp; 4-Agent &times; OS Matrix</h2>
        <p class="sec-sub">Zero-Lock-In Tier 1 host authority (<code>policy.toml</code>) paired with standalone Tier 2 repositories across Claude Code, Codex, Oh-My-Pi, and Antigravity.</p>
      </div>
    </div>
    <div class="evo-grid">
      <div class="card">
        <span class="badge" style="margin-bottom:8px">v1.0 — Manual Prompts</span>
        <h3>Static Silos &amp; Doc Rot</h3>
        <ul>
          <li>Per-tool duplicated markdown rules (Claude vs Codex drift).</li>
          <li>Unbounded prompt bloat (&gt;2,000 tok) degrading reasoning freedom.</li>
          <li>One-off errors promoted manually with zero TTL cleanup.</li>
        </ul>
      </div>
      <div class="card" style="border-color:rgba(129,140,248,.4)">
        <span class="badge badge-indigo" style="margin-bottom:8px">v2.0 — 2-Tier SSOT + WAL</span>
        <h3>Read-Only Symlink &amp; Nightly Funnel</h3>
        <ul>
          <li>Tier 1 <code>~/my-engineering-os</code> symlinked into Tier 2 workspaces.</li>
          <li>SQLite WAL async capture with 90-day <code>(session, branch)</code> dedup.</li>
          <li>Isolated <code>/tmp</code> worktree nightly curator + Morning PR Gate.</li>
        </ul>
      </div>
      <div class="card" style="border-color:rgba(56,189,248,.4)">
        <span class="badge badge-cyan" style="margin-bottom:8px">v2.5 — Universal Zero-Rot OS</span>
        <h3>4-Agent Sync, Stdlib Core &amp; Auto-Docs</h3>
        <ul>
          <li>100% Python 3.11+ stdlib core (0 MB idle RAM, Docker TRUNCATE fallback).</li>
          <li>Safe/replace 4-agent sync (<code>claude</code>, <code>codex</code>, <code>oh-my-pi</code>, <code>agy</code>).</li>
          <li><code>os-render-docs</code> pre-commit gate keeps SVG, HTML &amp; README byte-synced.</li>
        </ul>
      </div>
      <div class="card" style="border-color:rgba(52,211,153,.55)">
        <span class="badge badge-emerald" style="margin-bottom:8px">v2.6 — Zero-Lock-In &amp; Host Policy</span>
        <h3>Host-Only Control, Redaction &amp; Closed Retrieval</h3>
        <ul>
          <li><code>--adopt</code> writes ONLY host <code>policy.toml</code> (0B repo edits); optional staged-blob hook preserves <code>pre-commit.user</code>.</li>
          <li><code>redact_sensitive_text()</code> + worktree-invariant <code>project_id</code> + <code>OS_RUN_ACTIVE=1</code> dedup.</li>
          <li>Calibrated <code>500 / 800 / 1200</code> proxy budget, <code>global/rules/index.md</code> retrieval, and stack-branched <code>AST / proposals</code> curation.</li>
        </ul>
      </div>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Agent CLI</th>
            <th>Config Sync Target</th>
            <th>Capture Path (Day Hot Path)</th>
            <th>macOS (Darwin)</th>
            <th>Ubuntu (Linux)</th>
            <th>Docker (Headless)</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td class="mono" style="color:var(--cyan);font-weight:700">claude</td>
            <td class="mono">~/.claude/ (CLAUDE.md, rules-index.md, skills, settings.json)</td>
            <td class="mono">PostToolUse Bash -&gt; os-capture --hook (skip OS_RUN_ACTIVE=1)</td>
            <td><span class="badge badge-emerald">launchd + WAL</span></td>
            <td><span class="badge badge-emerald">systemd + WAL</span></td>
            <td><span class="badge badge-amber">cron + TRUNCATE</span></td>
          </tr>
          <tr>
            <td class="mono" style="color:var(--indigo);font-weight:700">codex</td>
            <td class="mono">~/.codex/ (AGENTS.md, rules-index.md, skills; preserves config.toml)</td>
            <td class="mono">os-run -- &lt;gate&gt; + os-capture record (redact() + policy.toml)</td>
            <td><span class="badge badge-emerald">launchd + WAL</span></td>
            <td><span class="badge badge-emerald">systemd + WAL</span></td>
            <td><span class="badge badge-amber">cron + TRUNCATE</span></td>
          </tr>
          <tr>
            <td class="mono" style="color:var(--emerald);font-weight:700">oh-my-pi</td>
            <td class="mono">~/.omp/agent &amp; ~/.pi/agent + rules-index.md + extensions/</td>
            <td class="mono">os-capture-ext.ts (skip OS_RUN_ACTIVE / ORCA_BOT_DAEMON)</td>
            <td><span class="badge badge-emerald">launchd + WAL</span></td>
            <td><span class="badge badge-emerald">systemd + WAL</span></td>
            <td><span class="badge badge-amber">cron + TRUNCATE</span></td>
          </tr>
          <tr>
            <td class="mono" style="color:var(--amber);font-weight:700">agy</td>
            <td class="mono">~/.gemini/antigravity/ (skills, AGENTS.md, rules-index.md)</td>
            <td class="mono">os-run -- &lt;gate&gt; + 09-os-capture (redact() + project_id)</td>
            <td><span class="badge badge-emerald">launchd + WAL</span></td>
            <td><span class="badge badge-emerald">systemd + WAL</span></td>
            <td><span class="badge badge-amber">cron + TRUNCATE</span></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section id="uml-viewer">
    <div class="sec-head">
      <div>
        <h2>3. Multi-UML 2.5 Interactive Architecture Viewer</h2>
        <p class="sec-sub">Click any classifier part, port, activity step, or state box to inspect its backing file or jump straight to its prompt card.</p>
      </div>
    </div>
    <div class="uml-toolbar">
      <div class="tab-group" role="tablist">
        <button class="btn active" data-uml-tab="cmp">1. cmp Composite Structure</button>
        <button class="btn" data-uml-tab="act">2. act Activity Swimlanes</button>
        <button class="btn" data-uml-tab="stm">3. stm State Machine</button>
      </div>
      <div class="btn-group">
        <button id="toggle-flow-btn" class="btn active">Flow Animation: ON</button>
        <button id="zoom-out-btn" class="btn">-</button>
        <button id="zoom-reset-btn" class="btn">100%</button>
        <button id="zoom-in-btn" class="btn">+</button>
      </div>
    </div>

    <div id="uml-viewport" class="uml-viewport flow-animated">
      <div id="uml-stage" class="uml-stage">
        <div id="uml-panel-cmp" class="uml-panel active">__CMP_SVG__</div>
        <div id="uml-panel-act" class="uml-panel">__ACT_SVG__</div>
        <div id="uml-panel-stm" class="uml-panel">
          __STM_SVG__
          <div class="stm-sim-bar">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
              <span class="mono" style="font-size:12px;font-weight:700;color:var(--cyan)">State Transition Simulator (90d Dedup &amp; Doc Rot GC)</span>
              <div class="btn-group">
                <button class="btn" data-stm-sim="hit1">1회 단발</button>
                <button class="btn btn-indigo" data-stm-sim="hit2">2회 Soft Rule + ssotize</button>
                <button class="btn btn-emerald" data-stm-sim="hit3">3회+ AutoFA Hard Gate</button>
                <button class="btn" style="border-color:rgba(251,113,133,.5);color:var(--rose)" data-stm-sim="docrot">버전 업 Doc Rot GC</button>
                <button class="btn" data-stm-sim="reset">Reset</button>
              </div>
            </div>
            <div id="stm-trace-output" class="stm-trace">시뮬레이션 시나리오 버튼을 클릭하면 90일 승격 가드 및 Doc Rot GC 전이 경로가 강조됩니다.</div>
          </div>
        </div>
      </div>
    </div>

    <div id="node-inspector" class="inspector-bar">
      <div class="inspector-info">
        <h4 id="insp-title">Node Inspector — 다이어그램의 노드나 포트를 클릭하세요</h4>
        <p id="insp-desc">선택한 컴포넌트의 실제 소스 파일 경로 또는 제어 프롬프트 카드로 즉시 이동할 수 있습니다.</p>
      </div>
      <div class="btn-group">
        <button id="insp-jump-file" class="btn btn-emerald" disabled>실제 파일 코드 보기</button>
        <button id="insp-jump-skill" class="btn btn-indigo" disabled>프롬프트 카드로 이동</button>
      </div>
    </div>
  </section>

  <section id="load-simulator">
    <div class="sec-head">
      <div>
        <h2>4. 100% Python Stdlib Rationale, Real-Time Load Simulator &amp; Open-Source Synergy</h2>
        <p class="sec-sub">Zero resident daemon, zero npm/node_modules dependency tree, deterministic performance across host &amp; container environments.</p>
      </div>
    </div>
    <div class="sim-layout">
      <div class="card">
        <h3 style="color:var(--cyan)">Workload Sliders</h3>
        <div class="slider-row">
          <div class="slider-label"><span>Daily Tool Calls</span><strong id="val-calls" class="mono">300 / day</strong></div>
          <input id="sl-calls" type="range" min="50" max="1000" step="10" value="300">
        </div>
        <div class="slider-row">
          <div class="slider-label"><span>Daily Failures / Corrections</span><strong id="val-fails" class="mono">18 / day</strong></div>
          <input id="sl-fails" type="range" min="0" max="150" step="1" value="18">
        </div>
        <div class="slider-row">
          <div class="slider-label"><span>Concurrent Agent Sessions</span><strong id="val-sessions" class="mono">2 sessions</strong></div>
          <input id="sl-sessions" type="range" min="1" max="8" step="1" value="2">
        </div>
        <div style="font-size:12px;color:var(--muted);border-top:1px solid var(--border);padding-top:10px">
          <strong>Why 100% Python 3.11+ Stdlib?</strong><br>
          <code>sqlite3</code>, <code>ast</code>, <code>fcntl</code>, <code>http.server</code>, <code>subprocess</code>가 내장되어 있어 가상환경·패키지 설치 없이 macOS/Ubuntu/Docker 어디서나 ~25ms 단발 실행 후 즉시 종료(Idle RAM 0 MB)합니다.
        </div>
      </div>
      <div class="card">
        <h3 style="color:var(--emerald)">Estimated Runtime &amp; Storage Impact</h3>
        <div class="sim-metrics">
          <div class="kpi-card"><div class="kpi-label">Hot-Path CPU</div><div id="sim-cpu" class="kpi-val" style="color:var(--cyan)">0.5s</div><div id="sim-cpu-pct" class="kpi-hint">0.002% of 8h day</div></div>
          <div class="kpi-card"><div class="kpi-label">Hook Latency</div><div id="sim-latency" class="kpi-val" style="color:var(--emerald)">26 ms</div><div class="kpi-hint">Fail-open exit 0</div></div>
          <div class="kpi-card"><div class="kpi-label">WAL Lock Wait</div><div id="sim-wal" class="kpi-val" style="color:var(--amber)">1.6 ms</div><div class="kpi-hint">busy_timeout=5000</div></div>
          <div class="kpi-card"><div class="kpi-label">Idle RAM</div><div class="kpi-val" style="color:var(--emerald)">0 MB</div><div class="kpi-hint">Zero background daemon</div></div>
          <div class="kpi-card"><div class="kpi-label">Stage 1 / Stage 2</div><div id="sim-stages" class="kpi-val" style="color:var(--indigo);font-size:16px">0.15s / 28s</div><div class="kpi-hint">0 tok vs candidates&gt;0</div></div>
          <div class="kpi-card"><div class="kpi-label">Annual DB Growth</div><div id="sim-db" class="kpi-val" style="color:var(--cyan)">27.6 MB/yr</div><div class="kpi-hint">90d TTL + VACUUM safe</div></div>
        </div>
      </div>
    </div>
    <div class="synergy-grid">
      <div class="card">
        <span class="badge badge-indigo">paperthin</span>
        <h3 style="margin-top:8px">ssotize &amp; re0-git Handoff</h3>
        <p style="font-size:12.5px;color:var(--muted);margin:0">야간 큐레이션 시 중복 마크다운 규칙을 단일 진실 원천으로 통합(<code>ssotize</code>)하고, 세션 종료 시 <code>07-re0-handoff</code>로 재현 가능한 커밋·브랜치 스냅샷을 남깁니다.</p>
      </div>
      <div class="card">
        <span class="badge badge-emerald">NVIDIA AutoFA</span>
        <h3 style="margin-top:8px">Stack-Branched Hard Gate Synthesis</h3>
        <p style="font-size:12.5px;color:var(--muted);margin:0">90일 내 3회+ 또는 <code>invariant</code> 위반 시 Python 스택은 결정론적 AST 검출기(<code>gates/detectors/auto_*.py</code>)를 합성해 Soft Rule을 대체하고, 비Python(<code>.mjs</code>/<code>.sh</code>/<code>.md</code>)은 스코프 규칙과 <code>gates/proposals/*.md</code> 네이티브 검증 스펙을 생성합니다.</p>
      </div>
      <div class="card">
        <span class="badge badge-cyan">utopia</span>
        <h3 style="margin-top:8px">Zero-Lock-In Engineering Loop</h3>
        <p style="font-size:12.5px;color:var(--muted);margin:0">보정 프록시 라우터(500 warn / 800 hard / 1200 max proxy tok), <code>policy.toml</code> 호스트 통제, <code>rules/index.md</code> 온디맨드 검색, 자동 문서화(<code>os-render-docs</code>)를 닫힌 루프로 연결합니다.</p>
      </div>
    </div>
  </section>

  <section id="code-inspector">
    <div class="sec-head">
      <div>
        <h2>5. Real-Disk-Synced 2-Tier File Tree &amp; Code Inspector</h2>
        <p class="sec-sub">Embedded verbatim from disk during <code>os-render-docs</code> (including <code>policy.toml.template</code>, <code>rules/index.md</code>, <code>gates/proposals/</code>, and <code>tests/</code>).</p>
      </div>
    </div>
    <div class="ide-grid">
      <div class="tree-pane">
        <div class="tree-search">
          <input id="file-search" class="input" type="search" placeholder="Search files (policy, index, proposals, tests)...">
        </div>
        <div id="file-tree-list" class="tree-list"></div>
      </div>
      <div class="code-pane">
        <div class="code-head">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <strong id="code-file-path" class="mono" style="font-size:12.5px;color:var(--cyan)">Select a file</strong>
            <span id="code-file-meta" class="badge">0 lines</span>
          </div>
          <button id="copy-code-btn" class="btn btn-emerald">Copy Code</button>
        </div>
        <div id="code-viewer" class="code-body"></div>
      </div>
    </div>
  </section>

  <section id="prompt-deck">
    <div class="sec-head">
      <div>
        <h2>6. 5-Step Daily Operations Stepper &amp; Control Prompt Copy Deck</h2>
        <p class="sec-sub">Rendered directly from <code>global/skills/*/SKILL.md</code>. One-click copy for Claude, Codex, Oh-My-Pi, and Antigravity.</p>
      </div>
    </div>
    <div id="ops-stepper" class="stepper"></div>
    <div id="ops-step-detail" class="step-detail"></div>

    <div class="prompt-filters">
      <div id="skill-cat-filters" class="btn-group"></div>
      <input id="skill-search" class="input" style="max-width:280px" type="search" placeholder="Filter skills by id or keyword...">
    </div>
    <div id="prompt-grid" class="prompt-grid"></div>
  </section>
</main>

<div id="toast" class="toast" role="status" aria-live="polite"></div>

<script src="../../state/live_metrics.js" onerror="window.__NO_LIVE_DB=true"></script>
<script>
window.OS_REPO_SNAPSHOT = __SNAPSHOT_JSON__;
window.OS_LIVE_METRICS = window.OS_LIVE_METRICS || __FALLBACK_METRICS_JSON__;

(function () {
  "use strict";
  const SNAP = window.OS_REPO_SNAPSHOT || {};
  const LIVE = window.OS_LIVE_METRICS || {};

  function el(id) { return document.getElementById(id); }
  function escHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  let toastTimer = null;
  function showToast(msg) {
    const t = el("toast");
    t.textContent = msg;
    t.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove("show"); }, 2200);
  }

  function copyText(text, label) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        showToast("Copied: " + label);
      }).catch(function () {
        fallbackCopy(text, label);
      });
    } else {
      fallbackCopy(text, label);
    }
  }
  function fallbackCopy(text, label) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); showToast("Copied: " + label); }
    catch (e) { showToast("Copy failed"); }
    document.body.removeChild(ta);
  }

  /* 1. Live Telemetry Hydration */
  (function hydrateTelemetry() {
    const pill = el("live-status-pill");
    const isOffline = !LIVE.updated_at || LIVE.updated_at === "static-snapshot" || LIVE.updated_at === "offline-snapshot";
    if (!window.__NO_LIVE_DB && !isOffline) {
      pill.textContent = "LIVE SQLITE DB";
      pill.className = "badge badge-emerald";
    } else {
      pill.textContent = "STATIC SNAPSHOT";
      pill.className = "badge badge-amber";
    }
    el("kpi-open-events").textContent = String(LIVE.open_events || 0);
    el("kpi-candidates").textContent = String(LIVE.candidates_90d || 0);
    el("kpi-active-rules").textContent = String(LIVE.active_rules_db || 0);
    el("metrics-updated-at").textContent = "updated: " + (LIVE.updated_at || "static-snapshot");

    const byAgent = LIVE.by_agent || {};
    const agents = [
      { key: "claude", color: "#38bdf8" },
      { key: "codex", color: "#818cf8" },
      { key: "oh-my-pi", color: "#34d399" },
      { key: "agy", color: "#fbbf24" },
      { key: "manual", color: "#94a3b8" }
    ];
    let total = 0;
    agents.forEach(function (a) { total += Number(byAgent[a.key] || 0); });
    const bar = el("agent-dist-bar");
    const legend = el("agent-dist-legend");
    bar.innerHTML = "";
    legend.innerHTML = "";
    agents.forEach(function (a) {
      const count = Number(byAgent[a.key] || 0);
      const pct = total > 0 ? (count / total) * 100 : 20;
      const seg = document.createElement("div");
      seg.style.width = pct.toFixed(1) + "%";
      seg.style.background = a.color;
      seg.style.opacity = total > 0 ? "1" : "0.25";
      seg.title = a.key + ": " + count;
      bar.appendChild(seg);

      const item = document.createElement("span");
      item.innerHTML = '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:' + a.color + ';margin-right:5px"></span>' + escHtml(a.key) + ": " + count;
      legend.appendChild(item);
    });
  })();

  /* 3. Multi-UML 2.5 Viewer & Inspector */
  const NODE_META = {
    "cmp-rules": { title: "Tier 1 Global Rules & Index", desc: "global/rules/index.md 온디맨드 인덱스(<=25 항목, <=350 proxy tok)와 Bad/Good + delete_cond 규칙 저장소.", file: "global/rules/index.md", skill: "08-ssotize-audit" },
    "cmp-policy": { title: "Host-Only Policy Authority", desc: "외부 저장소를 수정하지 않고 ~/.config/engineering-os/policy.toml에서 데몬/종료코드 제외, 500/800/1200 한도, --adopt 등록을 통제합니다.", file: "templates/policy.toml.template", skill: "04-impact-check" },
    "cmp-skills": { title: "Control Skills (01..__SKILLS_COUNT__)", desc: "4대 에이전트에 심볼릭 링크로 배포되는 __SKILLS_COUNT__개 제어 프롬프트 스킬.", file: "global/skills/01-plan-gate/SKILL.md", skill: "01-plan-gate" },
    "cmp-ledger": { title: "SQLite WAL Event Ledger", desc: "redact_sensitive_text() 적용 + git-common-dir 기반 project_id로 워크트리 통합 집계하는 events/rule_registry 스키마.", file: "state/schema.sql", skill: "09-os-capture" },
    "cmp-renderer": { title: "Zero-Rot Docs Renderer", desc: "실제 디스크/스테이지 인벤토리를 스캔해 4종 SVG, 대시보드 HTML, README를 동기화합니다.", file: "bin/os-render-docs", skill: "08-ssotize-audit" },
    "cmp-gates": { title: "Hard Gate AST Detectors", desc: "Python 스택의 반복 위반(3회+ 또는 invariant)을 결정론적 AST 검사로 차단합니다.", file: "gates/detectors/check_layer_boundary.py", skill: "04-impact-check" },
    "cmp-proposals": { title: "Non-Python Gate Proposals", desc: "Node .mjs/Shell/Markdown 스택 반복 오류에 대해 대상 저장소 PR 이관용 네이티브 테스트 스펙(gates/proposals/*.md)을 제공합니다.", file: "gates/proposals/README.md", skill: "04-impact-check" },
    "cmp-port-symlink": { title: "Port p_symlink", desc: "Tier 1 SSOT(global-base.md + rules-index.md + skills)를 4대 에이전트 디렉토리에 연결.", file: "bin/os-sync-agents", skill: null },
    "cmp-port-wal": { title: "Port p_wal_append", desc: "Day Hot Path에서 policy.toml 필터 및 redact() 적용 후 ~25ms 내 SQLite WAL에 실패 이벤트를 기록.", file: "bin/os-capture", skill: "09-os-capture" },
    "cmp-port-gate": { title: "Port p_hard_gate", desc: "pre-commit 시점에 스테이지된 AGENTS.md 블롭(git show :AGENTS.md)과 레이어 경계 AST 게이트를 검증.", file: "gates/detectors/check_layer_boundary.py", skill: "04-impact-check" },
    "cmp-sync": { title: "os-sync-agents", desc: "policy.toml 초기 시드 및 global-base.md + rules-index.md를 4대 에이전트에 무파괴 동기화.", file: "bin/os-sync-agents", skill: null },
    "cmp-omp": { title: "Oh-My-Pi Extension", desc: "OS_RUN_ACTIVE=1 및 ORCA_BOT_DAEMON=1을 즉시 건너뛰고 실패만 os-capture로 전달합니다.", file: "adapters/oh-my-pi/os-capture-ext.ts", skill: "09-os-capture" },
    "cmp-capture": { title: "os-capture (Fail-Open)", desc: "OS_RUN_ACTIVE=1 중복 차단, policy.toml 필터링, redact() 마스킹, project_id 부여 후 항상 exit 0 반환.", file: "bin/os-capture", skill: "09-os-capture" },
    "cmp-osrun": { title: "os-run (OS_RUN_ACTIVE=1)", desc: "codex/agy 단일 검증 게이트 래퍼. OS_RUN_ACTIVE=1을 주입해 훅 중복 기록을 막고 실패만 기록.", file: "bin/os-run", skill: "03-atomic-impl" },
    "cmp-common": { title: "lib/common.py", desc: "100% Python stdlib 공용 런타임(policy.toml, redact(), resolve_project_identity(), stdlib-bpe-proxy-v2, WAL).", file: "lib/common.py", skill: null },
    "cmp-port-router": { title: "Port p_router", desc: "500 warn / 800 hard / 1200 max 보정 프록시와 코드블록 0개 불변조건을 지키는 독립형 라우터 바인딩.", file: "templates/AGENTS.router.md", skill: "01-plan-gate" },
    "cmp-port-osrun": { title: "Port p_os_run", desc: "단독 검증 명령을 감싸고 OS_RUN_ACTIVE=1과 redact()를 적용하는 선택적 실행 포트.", file: "bin/os-run", skill: "02-test-first" },
    "cmp-router": { title: "AGENTS.router.md", desc: "os-run/홈경로 하드코딩이 0개인 독립형 프로젝트 라우터 템플릿(500 warn / 800 hard proxy tok, 0 code blocks).", file: "templates/AGENTS.router.md", skill: "01-plan-gate" },
    "cmp-invariants": { title: "INVARIANTS.template.md", desc: "독립 실행 가능한 프로젝트 불변조건 선언서 및 OS_HOME 가드 포함 선택적 .envrc.", file: "templates/INVARIANTS.template.md", skill: "04-impact-check" },
    "cmp-init": { title: "bin/os-init-project", desc: "기본 --adopt(대상 저장소 0B 수정, policy.toml에만 등록) 및 선택적 --install-hook(staged blob + pre-commit.user 보존).", file: "bin/os-init-project", skill: "01-plan-gate" },
    "cmp-curate": { title: "bin/os-curate", desc: "사전 redact() 적용 후 Python은 AST 검출기, 비Python은 스코프 규칙 + gates/proposals/*.md를 생성합니다.", file: "bin/os-curate", skill: "08-ssotize-audit" },
    "cmp-review": { title: "bin/os-review", desc: "아침 PR 게이트: apply 시 rule_registry(project_id, scope) 반영 및 global/rules/index.md 결정론적 재생성.", file: "bin/os-review", skill: "07-re0-handoff" },
    "cmp-port-wt": { title: "Port p_worktree_iso", desc: "사용자 작업 트리를 건드리지 않고 /tmp/os-curate-* 격리 워크트리에서 커밋 후 삭제.", file: "bin/os-curate", skill: "08-ssotize-audit" },
    "act-research": { title: "⑤ Research + rules/index.md", desc: "코드베이스의 실제 파일과 rules-index.md 매칭 규칙을 먼저 온디맨드로 확인합니다.", file: "global/rules/index.md", skill: "05-research-fact" },
    "act-plan": { title: "① Plan & ② Test 승인", desc: "구현 전 인터페이스 설계와 실패 테스트 케이스를 먼저 합의합니다.", file: "global/skills/01-plan-gate/SKILL.md", skill: "01-plan-gate" },
    "act-impact": { title: "④ Impact & ⑥ Walkthrough", desc: "사이드 이펙트 자가 검증 후 실행 경로 역추적으로 멘탈 모델을 복구합니다.", file: "global/skills/04-impact-check/SKILL.md", skill: "04-impact-check" },
    "act-handoff": { title: "⑦ re0-git Handoff", desc: "세션 종료 시 커밋·브랜치·다음 액션 스냅샷을 표준 인계합니다.", file: "global/skills/07-re0-handoff/SKILL.md", skill: "07-re0-handoff" },
    "act-atomic": { title: "③ 소단위 구현 (<200줄)", desc: "커밋 단위를 200줄 이내로 제한하고 claude/omp는 일반 명령, codex/agy는 os-run --으로 검증합니다.", file: "global/skills/03-atomic-impl/SKILL.md", skill: "03-atomic-impl" },
    "act-gate": { title: "Gate / Policy 판정", desc: "통과 시 Impact 검증으로, 실패 시 policy.toml 제외 규칙 평가 후 redact() 적용 기록.", file: "templates/policy.toml.template", skill: "02-test-first" },
    "act-capture": { title: "policy.toml + redact() 캡처", desc: "데몬·예외 종료코드를 필터링하고 시크릿/이메일/홈경로를 마스킹해 SQLite WAL에 기록.", file: "bin/os-capture", skill: "09-os-capture" },
    "act-dedup": { title: "90d Dedup + project_id", desc: "git-common-dir 기반 project_id로 링크드 워크트리를 통합하고 (session_id, git_branch) 중복 제거.", file: "state/schema.sql", skill: "09-os-capture" },
    "act-precommit": { title: "Staged Hook & Live Metrics", desc: "git show :AGENTS.md 블롭 예산 검증(500/800/1200) 및 pre-commit.user 종료코드 보존.", file: "bin/check-router-budget", skill: null },
    "act-scheduler": { title: "04:00 Scheduler", desc: "macOS launchd / Ubuntu systemd timer / Docker cron 자동 등록기.", file: "bin/install-scheduler", skill: null },
    "act-stage1": { title: "Stage 1: 0-Token 스캔", desc: "SQLite 90일 후보(project_spread 포함)와 Doc Rot 대상을 0.15초 내 0토큰으로 판별.", file: "bin/os-curate", skill: "08-ssotize-audit" },
    "act-worktree": { title: "/tmp Worktree 생성", desc: "후보 존재 시에만 격리된 /tmp/os-curate-* 워크트리를 생성하고 finally에서 삭제.", file: "bin/os-curate", skill: "08-ssotize-audit" },
    "act-ssotize": { title: "Stack-Branched Curation + Docs", desc: "Python은 AST 검출기, 비Python은 스코프 규칙 + gates/proposals/*.md 및 docs 동기화를 수행.", file: "lib/arch_spec.py", skill: "08-ssotize-audit" },
    "act-pr": { title: "Draft PR & index.md 갱신", desc: "os-review apply로 검증·병합하고 global/rules/index.md를 결정론적으로 재컴파일합니다.", file: "bin/os-review", skill: "07-re0-handoff" },
    "stm-raw": { title: "RawEventCaptured", desc: "redact_sensitive_text() + resolve_project_identity() + (session_id, git_branch) 90일 집계.", file: "state/schema.sql", skill: "09-os-capture" },
    "stm-ignored": { title: "IgnoredSingleHit", desc: "1회 단발성 실수는 LLM을 호출하지 않고 90일 후 자동 만료(expired).", file: "bin/os-curate", skill: null },
    "stm-soft": { title: "SoftRuleStaged", desc: "2회 반복 패턴은 scope(project:<id>|global) + Bad/Good + delete_cond와 함께 ssotize 통합 후 index.md 반영.", file: "global/rules/python-core.md", skill: "08-ssotize-audit" },
    "stm-hard": { title: "HardGateOrProposal", desc: "3회+ 반복 또는 invariant 위반 시 Python은 AST 검출기, 비Python은 gates/proposals/<id>-<slug>.md를 생성합니다.", file: "gates/proposals/README.md", skill: "04-impact-check" },
    "stm-purged": { title: "PurgedByDocRotGC", desc: "패키지 업그레이드나 경로 변경으로 delete_cond 충족 시 노후 규칙을 삭제하고 index.md에서 제거.", file: "bin/os-curate", skill: "08-ssotize-audit" }
  };

  let selectedFile = null;
  let selectedSkill = null;

  function selectUmlNode(nodeId) {
    document.querySelectorAll(".uml-node.selected").forEach(function (n) { n.classList.remove("selected"); });
    document.querySelectorAll('.uml-node[data-node-id="' + nodeId + '"]').forEach(function (n) { n.classList.add("selected"); });
    const meta = NODE_META[nodeId];
    if (!meta) return;
    el("insp-title").textContent = meta.title + (meta.file ? "  (" + meta.file + ")" : "");
    el("insp-desc").textContent = meta.desc;
    selectedFile = meta.file;
    selectedSkill = meta.skill;
    el("insp-jump-file").disabled = !selectedFile;
    el("insp-jump-skill").disabled = !selectedSkill;
  }

  document.querySelectorAll(".uml-node").forEach(function (node) {
    node.addEventListener("click", function () {
      selectUmlNode(node.getAttribute("data-node-id"));
    });
  });

  document.querySelectorAll("[data-uml-tab]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const tab = btn.getAttribute("data-uml-tab");
      document.querySelectorAll("[data-uml-tab]").forEach(function (b) { b.classList.toggle("active", b === btn); });
      document.querySelectorAll(".uml-panel").forEach(function (p) { p.classList.remove("active"); });
      const panel = el("uml-panel-" + tab);
      if (panel) panel.classList.add("active");
    });
  });

  let flowOn = true;
  el("toggle-flow-btn").addEventListener("click", function () {
    flowOn = !flowOn;
    el("uml-viewport").classList.toggle("flow-animated", flowOn);
    this.classList.toggle("active", flowOn);
    this.textContent = "Flow Animation: " + (flowOn ? "ON" : "OFF");
  });

  let zoom = 1.0;
  function applyZoom() {
    const pct = Math.round(zoom * 100) + "%";
    const stage = el("uml-stage");
    stage.style.transform = "none";
    stage.style.width = pct;
    stage.style.minWidth = zoom > 1.0 ? pct : "";
    el("zoom-reset-btn").textContent = pct;
  }
  el("zoom-in-btn").addEventListener("click", function () { zoom = Math.min(1.5, zoom + 0.1); applyZoom(); });
  el("zoom-out-btn").addEventListener("click", function () { zoom = Math.max(0.7, zoom - 0.1); applyZoom(); });
  el("zoom-reset-btn").addEventListener("click", function () { zoom = 1.0; applyZoom(); });

  const STM_SCENARIOS = {
    hit1: {
      states: ["stm-raw", "stm-ignored", "stm-expired"],
      edges: ["edge-hit1", "edge-expired"],
      text: "[1회 단발] RawEventCaptured (redact() + project_id, distinct_hits=1) -> IgnoredSingleHit (0 tokens) -> 90일 경과 후 Expired(◉)."
    },
    hit2: {
      states: ["stm-raw", "stm-soft"],
      edges: ["edge-hit2"],
      text: "[2회 Soft Rule + index.md] RawEventCaptured (distinct_hits=2) -> SoftRuleStaged: scope(project:<id>|global) + Bad/Good + delete_cond -> os-review apply 시 global/rules/index.md 자동 갱신."
    },
    hit3: {
      states: ["stm-raw", "stm-hard"],
      edges: ["edge-hit3"],
      text: "[3회+ 스택 분기] Python 스택은 gates/detectors/auto_*.py AST 검출기 합성 후 Soft Rule 삭제; Node/Shell/Markdown 등 비Python은 스코프 규칙 + gates/proposals/<id>-<slug>.md PR 스펙을 생성합니다."
    },
    docrot: {
      states: ["stm-soft", "stm-purged"],
      edges: ["edge-gc", "edge-purged-end"],
      text: "[버전 업 Doc Rot GC] SoftRuleStaged의 delete_cond(예: python>=3.13, deprecated path 제거) 충족 감지 -> PurgedByDocRotGC: 노후 규칙 삭제 및 global/rules/index.md 정리 -> ◉."
    }
  };

  document.querySelectorAll("[data-stm-sim]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const key = btn.getAttribute("data-stm-sim");
      const allStates = document.querySelectorAll(".stm-state");
      const allEdges = document.querySelectorAll(".stm-edge");
      allStates.forEach(function (s) { s.classList.remove("sim-active", "sim-dim"); });
      allEdges.forEach(function (e) { e.classList.remove("sim-active", "sim-dim"); });
      if (key === "reset" || !STM_SCENARIOS[key]) {
        el("stm-trace-output").textContent = "시뮬레이션 초기화됨. 시나리오 버튼을 선택해 전이 경로를 확인하세요.";
        return;
      }
      const sc = STM_SCENARIOS[key];
      allStates.forEach(function (s) {
        if (sc.states.indexOf(s.id) >= 0) s.classList.add("sim-active");
        else s.classList.add("sim-dim");
      });
      allEdges.forEach(function (e) {
        if (sc.edges.indexOf(e.id) >= 0) e.classList.add("sim-active");
        else e.classList.add("sim-dim");
      });
      el("stm-trace-output").textContent = sc.text;
    });
  });

  /* 4. Real-Time Load Simulator */
  function updateLoadSim() {
    const calls = Number(el("sl-calls").value);
    const fails = Number(el("sl-fails").value);
    const sess = Number(el("sl-sessions").value);
    el("val-calls").textContent = calls + " / day";
    el("val-fails").textContent = fails + " / day";
    el("val-sessions").textContent = sess + (sess === 1 ? " session" : " sessions");

    const latencyMs = 24 + sess * 1.4;
    const walMs = 1.1 + (sess - 1) * 0.45;
    const cpuSec = (fails * (latencyMs / 1000)) + (calls * 0.0004);
    const pctWorkday = (cpuSec / 28800) * 100;
    const stage1Sec = Math.min(0.45, 0.09 + fails * 0.0012);
    const stage2Sec = fails === 0 ? 0 : Math.min(90, Math.round(15 + Math.min(fails, 60) * 0.9));
    const annualDbMb = (fails * 365 * 4.2) / 1024 + 0.6;

    el("sim-cpu").textContent = cpuSec.toFixed(2) + "s";
    el("sim-cpu-pct").textContent = pctWorkday.toFixed(4) + "% of 8h day";
    el("sim-latency").textContent = "~" + Math.round(latencyMs) + " ms";
    el("sim-wal").textContent = "~" + walMs.toFixed(1) + " ms";
    el("sim-stages").textContent = stage1Sec.toFixed(2) + "s / " + (stage2Sec ? stage2Sec + "s" : "0s skip");
    el("sim-db").textContent = "~" + annualDbMb.toFixed(1) + " MB/yr";
  }
  ["sl-calls", "sl-fails", "sl-sessions"].forEach(function (id) {
    el(id).addEventListener("input", updateLoadSim);
  });
  updateLoadSim();

  /* 5. Real-Disk-Synced 2-Tier File Tree & Code Inspector */
  const FILES = SNAP.files || {};
  const FILE_KEYS = Object.keys(FILES);
  let activeFileKey = FILE_KEYS.indexOf("templates/AGENTS.router.md") >= 0
    ? "templates/AGENTS.router.md"
    : (FILE_KEYS[0] || null);

  function highlightLine(rawLine, lang) {
    const line = String(rawLine);
    if (lang === "markdown") {
      return /^#+\s/.test(line) ? '<span class="tok-kw">' + escHtml(line) + '</span>' : escHtml(line);
    }
    let re = null;
    if (lang === "python") {
      re = /#.*$|\b(?:def|class|return|import|from|if|elif|else|for|while|try|except|finally|with|as|raise|yield|None|True|False)\b/g;
    } else if (lang === "shell") {
      re = /#.*$|\b(?:if|then|else|elif|fi|for|do|done|case|esac|export|local|return|exit|set|source)\b/g;
    } else if (lang === "sql") {
      re = /--.*$|\b(?:CREATE|TABLE|VIEW|INDEX|IF|NOT|EXISTS|SELECT|FROM|WHERE|GROUP|BY|HAVING|CHECK|IN|INTEGER|TEXT|PRIMARY|KEY|DEFAULT|AS|AND|OR)\b/gi;
    } else if (lang === "typescript") {
      re = /\/\/.*$|\b(?:export|default|function|const|let|var|if|else|try|catch|return|import|from|new|true|false|null|interface|type)\b/g;
    } else if (lang === "toml") {
      re = /#.*$|^\s*\[+[^\]]+\]+|\b(?:true|false)\b/g;
    }
    if (!re) return escHtml(line);
    let out = "";
    let last = 0;
    let m;
    while ((m = re.exec(line)) !== null) {
      if (m.index > last) out += escHtml(line.slice(last, m.index));
      const tok = m[0];
      const isCmt = tok.startsWith("#") || tok.startsWith("--") || tok.startsWith("//");
      const cls = isCmt ? "tok-cmt" : "tok-kw";
      out += '<span class="' + cls + '">' + escHtml(tok) + '</span>';
      last = m.index + tok.length;
    }
    if (last < line.length) out += escHtml(line.slice(last));
    return out;
  }

  function renderFileTree(filterText) {
    const q = (filterText || "").trim().toLowerCase();
    const container = el("file-tree-list");
    container.innerHTML = "";
    const groups = {};
    FILE_KEYS.forEach(function (key) {
      const f = FILES[key];
      if (q && key.toLowerCase().indexOf(q) < 0 && f.group.toLowerCase().indexOf(q) < 0) return;
      const gKey = (f.tier === "tier2" ? "Tier 2 · " : "Tier 1 · ") + f.group;
      if (!groups[gKey]) groups[gKey] = [];
      groups[gKey].push(f);
    });
    Object.keys(groups).forEach(function (gTitle) {
      const hdr = document.createElement("div");
      hdr.className = "tree-group-title";
      hdr.textContent = gTitle;
      container.appendChild(hdr);
      groups[gTitle].forEach(function (f) {
        const btn = document.createElement("button");
        btn.className = "tree-item" + (f.relpath === activeFileKey ? " active" : "");
        btn.innerHTML = '<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + escHtml(f.relpath) + '</span><span style="color:var(--subtle);font-size:10px">' + f.lines + 'L</span>';
        btn.addEventListener("click", function () { openFile(f.relpath); });
        container.appendChild(btn);
      });
    });
  }

  function openFile(relpath) {
    if (!FILES[relpath]) return;
    activeFileKey = relpath;
    const f = FILES[relpath];
    el("code-file-path").textContent = f.display_path || f.relpath;
    el("code-file-meta").textContent = f.lines + " lines · " + f.tokens + " proxy tok · " + f.lang;
    const lines = String(f.content || "").split("\n");
    const htmlLines = lines.map(function (line, idx) {
      return '<div class="code-line"><span class="ln">' + (idx + 1) + '</span><span class="lc">' + highlightLine(line, f.lang) + '</span></div>';
    });
    el("code-viewer").innerHTML = htmlLines.join("");
    renderFileTree(el("file-search").value);
  }

  el("file-search").addEventListener("input", function () { renderFileTree(this.value); });
  el("copy-code-btn").addEventListener("click", function () {
    if (!activeFileKey || !FILES[activeFileKey]) return;
    copyText(FILES[activeFileKey].content || "", activeFileKey);
  });
  if (activeFileKey) openFile(activeFileKey); else renderFileTree("");

  el("insp-jump-file").addEventListener("click", function () {
    if (!selectedFile) return;
    if (FILES[selectedFile]) {
      el("file-search").value = "";
      openFile(selectedFile);
    }
    el("code-inspector").scrollIntoView({ behavior: "smooth" });
  });

  /* 6. 5-Step Daily Operations Stepper & Prompt Copy Deck */
  const OPS_STEPS = [
    { num: "Step 1", title: "Zero-Lock-In Adopt & Sync", cmd: "os-sync-agents --mode safe && os-init-project --adopt .", desc: "policy.toml 시드 및 global-base + rules-index.md를 4대 에이전트에 동기화하고, 대상 저장소를 0바이트도 수정하지 않은 채 호스트 policy.toml에 등록합니다(선택: --install-hook)." },
    { num: "Step 2", title: "Research, Index & Plan", cmd: "Skills: 05-research-fact -> 01-plan-gate -> 02-test-first", desc: "rules-index.md에서 스택/프로젝트 일치 규칙을 온디맨드로 읽고, 인터페이스 설계와 실패 테스트를 먼저 승인받습니다." },
    { num: "Step 3", title: "Atomic Build & Safe Capture", cmd: "pytest -q  # claude/omp passive; codex/agy: os-run -- pytest -q", desc: "200줄 이내로 구현하고 claude/omp는 훅으로 자동 수집, codex/agy는 단일 검증 게이트만 os-run --으로 감쌉니다(OS_RUN_ACTIVE=1 중복 차단 + redact())." },
    { num: "Step 4", title: "Impact & Handoff", cmd: "Skills: 04-impact-check -> 06-walkthrough -> 07-re0-handoff", desc: "사이드 이펙트 검증 후 실행 경로 역추적으로 멘탈 모델을 복구하고 re0-git 인계 스냅샷을 남깁니다." },
    { num: "Step 5", title: "Morning PR Gate & Index", cmd: "os-review status && os-review diff && os-review apply <branch>", desc: "04:00 스택 분기 큐레이터(Python AST 또는 non-Python proposals/*.md)가 만든 curate/* PR을 검토·병합하고 global/rules/index.md를 자동 갱신합니다." }
  ];

  let activeStepIdx = 0;
  function renderStepper() {
    const stepper = el("ops-stepper");
    stepper.innerHTML = "";
    OPS_STEPS.forEach(function (st, idx) {
      const b = document.createElement("button");
      b.className = "step-btn" + (idx === activeStepIdx ? " active" : "");
      b.innerHTML = '<div class="mono" style="font-size:10.5px;color:var(--cyan)">' + escHtml(st.num) + '</div><div style="font-weight:700;font-size:13.5px;margin-top:3px">' + escHtml(st.title) + '</div>';
      b.addEventListener("click", function () { activeStepIdx = idx; renderStepper(); });
      stepper.appendChild(b);
    });
    const cur = OPS_STEPS[activeStepIdx];
    el("ops-step-detail").innerHTML =
      '<div><div style="font-weight:700;margin-bottom:4px">' + escHtml(cur.num + " — " + cur.title) + '</div>' +
      '<div style="font-size:12.5px;color:var(--muted);margin-bottom:6px">' + escHtml(cur.desc) + '</div>' +
      '<code class="mono" style="font-size:12px;color:var(--emerald)">' + escHtml(cur.cmd) + '</code></div>' +
      '<button id="copy-step-cmd" class="btn btn-emerald">Copy Command</button>';
    el("copy-step-cmd").addEventListener("click", function () { copyText(cur.cmd, cur.num); });
  }
  renderStepper();

  const SKILLS = SNAP.skills || [];
  let activeCategory = "all";

  function renderCategoryFilters() {
    const cats = ["all"];
    SKILLS.forEach(function (sk) {
      if (cats.indexOf(sk.category) < 0) cats.push(sk.category);
    });
    const wrap = el("skill-cat-filters");
    wrap.innerHTML = "";
    cats.forEach(function (cat) {
      const b = document.createElement("button");
      b.className = "btn" + (cat === activeCategory ? " active" : "");
      b.textContent = cat === "all" ? "All (" + SKILLS.length + ")" : cat;
      b.addEventListener("click", function () {
        activeCategory = cat;
        renderCategoryFilters();
        renderSkillDeck();
      });
      wrap.appendChild(b);
    });
  }

  function renderSkillDeck(highlightId) {
    const q = (el("skill-search").value || "").trim().toLowerCase();
    const grid = el("prompt-grid");
    grid.innerHTML = "";
    SKILLS.forEach(function (sk) {
      if (activeCategory !== "all" && sk.category !== activeCategory) return;
      if (q && (sk.id + " " + sk.name + " " + sk.description + " " + sk.category).toLowerCase().indexOf(q) < 0) return;
      const card = document.createElement("div");
      card.className = "prompt-card" + (highlightId === sk.id ? " highlight" : "");
      card.id = "skill-card-" + sk.id;
      card.innerHTML =
        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">' +
          '<strong class="mono" style="color:var(--cyan);font-size:13px">' + escHtml(sk.id) + '</strong>' +
          '<span class="badge badge-indigo">' + escHtml(sk.category) + '</span>' +
        '</div>' +
        '<div style="font-size:12.5px;color:var(--muted)">' + escHtml(sk.description) + '</div>' +
        '<pre class="prompt-preview">' + escHtml(sk.body || "") + '</pre>' +
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-top:auto;padding-top:4px">' +
          '<span class="mono" style="font-size:11px;color:var(--subtle)">' + sk.tokens + ' tok · ' + escHtml(sk.relpath) + '</span>' +
          '<button class="btn btn-emerald" data-copy-skill="' + escHtml(sk.id) + '">Copy Prompt</button>' +
        '</div>';
      grid.appendChild(card);
    });
    grid.querySelectorAll("[data-copy-skill]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const sid = btn.getAttribute("data-copy-skill");
        const found = SKILLS.find(function (x) { return x.id === sid; });
        if (found) copyText(found.body || "", found.id);
      });
    });
  }

  el("skill-search").addEventListener("input", function () { renderSkillDeck(); });
  renderCategoryFilters();
  renderSkillDeck();

  el("insp-jump-skill").addEventListener("click", function () {
    if (!selectedSkill) return;
    activeCategory = "all";
    el("skill-search").value = "";
    renderCategoryFilters();
    renderSkillDeck(selectedSkill);
    const target = el("skill-card-" + selectedSkill) || el("prompt-deck");
    target.scrollIntoView({ behavior: "smooth", block: "center" });
  });
})();
</script>
</body>
</html>
"""


def render_dashboard_html(inv: dict[str, Any]) -> str:
    """Generate a 100% self-contained single-file HTML5 dashboard with zero external URLs."""
    c = inv["counts"]
    router = inv["router"]
    snapshot_json = _safe_inline_json(inv)
    fallback_metrics_json = _safe_inline_json(
        {
            "open_events": 0,
            "candidates_90d": 0,
            "active_rules_db": 0,
            "by_agent": {"claude": 0, "codex": 0, "oh-my-pi": 0, "agy": 0, "manual": 0},
            "by_os": {"darwin": 0, "linux": 0, "linux-docker": 0},
            "recent_candidates": [],
            "updated_at": "static-snapshot",
        }
    )
    if not router.get("ok"):
        router_status = "CHECK"
        router_cls = "badge-rose"
    elif router.get("warn"):
        router_status = "WARN"
        router_cls = "badge-amber"
    else:
        router_status = "PASS"
        router_cls = "badge-emerald"

    replacements = {
        "__VERSION__": _esc(inv["version"]),
        "__SANS_FONT__": SANS_FONT,
        "__MONO_FONT__": MONO_FONT,
        "__SPEC_HASH7__": _esc(inv["spec_hash7"]),
        "__ROUTER_CLS__": router_cls,
        "__ROUTER_TOKENS__": str(c["router_tokens"]),
        "__ROUTER_LIMIT__": str(c["router_limit"]),
        "__ROUTER_WARN_LIMIT__": str(c.get("router_warn_limit", DEFAULT_ROUTER_WARN_LIMIT)),
        "__ROUTER_HARD_LIMIT__": str(c.get("router_hard_limit", DEFAULT_ROUTER_HARD_LIMIT)),
        "__ROUTER_ABS_MAX__": str(c.get("router_absolute_max", DEFAULT_ROUTER_ABSOLUTE_MAX)),
        "__TOKEN_ESTIMATOR__": _esc(router.get("estimator", DEFAULT_TOKEN_ESTIMATOR)),
        "__ROUTER_STATUS__": router_status,
        "__SOURCE_FILE_COUNT__": str(inv["source_file_count"]),
        "__RULES_COUNT__": str(c["rules"]),
        "__RULES_INDEX_ENTRIES__": str(c.get("rules_index_entries", 0)),
        "__RULES_INDEX_TOKENS__": str(c.get("rules_index_tokens", 0)),
        "__SKILLS_COUNT__": str(c["skills"]),
        "__GATES_COUNT__": str(c["gates"]),
        "__PROPOSALS_COUNT__": str(c.get("proposals", 0)),
        "__TESTS_COUNT__": str(c.get("tests", 0)),
        "__CMP_SVG__": _inline_uml_cmp_svg(inv),
        "__ACT_SVG__": _inline_uml_act_svg(),
        "__STM_SVG__": _inline_uml_stm_svg(),
        "__SNAPSHOT_JSON__": snapshot_json,
        "__FALLBACK_METRICS_JSON__": fallback_metrics_json,
    }
    pattern = re.compile("|".join(re.escape(k) for k in replacements))
    return pattern.sub(lambda match: replacements[match.group(0)], _DASHBOARD_HTML_TEMPLATE)


# ---------------------------------------------------------------------------
# README.md Renderer
# ---------------------------------------------------------------------------


def _md_escape(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def render_readme(inv: dict[str, Any]) -> str:
    """Render deterministic README.md synchronized with actual disk inventory."""
    c = inv["counts"]
    router = inv["router"]
    warn_lim = c.get("router_warn_limit", DEFAULT_ROUTER_WARN_LIMIT)
    hard_lim = c.get("router_hard_limit", c.get("router_limit", DEFAULT_ROUTER_HARD_LIMIT))
    abs_max = c.get("router_absolute_max", DEFAULT_ROUTER_ABSOLUTE_MAX)
    estimator = router.get("estimator", DEFAULT_TOKEN_ESTIMATOR)
    if not router.get("ok"):
        router_badge = "FAIL"
    elif router.get("warn"):
        router_badge = "WARN"
    else:
        router_badge = "PASS"
    code_block_state = "0 fenced blocks" if not router.get("has_code_block") else "HAS CODE BLOCKS"
    idx = inv.get("rules_index", {})
    idx_status = "present" if idx.get("exists") else "missing"

    lines: list[str] = [
        f"# ArousOS v{inv['version']} — AI-Native Personal Engineering OS",
        "",
        (
            f"`v{inv['version']}` "
            "`Zero-Lock-In` "
            f"`Spec #{inv['spec_hash7']}` "
            f"`Rules: {c['rules']}` "
            f"`Skills: {c['skills']}` "
            f"`Hard Gates: {c['gates']}` "
            f"`Proposals: {c.get('proposals', 0)}` "
            f"`Tests: {c.get('tests', 0)}` "
            f"`Router Budget: {c['router_tokens']}/{warn_lim} warn · {hard_lim} hard proxy tok ({router_badge})` "
            "`Python 3.11+ Stdlib` "
            "`macOS · Ubuntu · Docker` "
            "`Agents: claude · codex · oh-my-pi · agy`"
        ),
        "",
        (
            "Zero-Lock-In 2-Tier Single Source of Truth (`~/my-engineering-os` + host `~/.config/engineering-os/policy.toml`) for "
            "**Claude Code**, **Codex**, **Oh-My-Pi**, and **Antigravity**. "
            "Built 100% on the Python 3.11+ standard library with non-destructive `--adopt` onboarding (`0B` target repo writes), "
            "pre-storage secret/home-path redaction, worktree-invariant `project_id` tracking, indexed rule retrieval (`global/rules/index.md`), "
            "and stack-branched `/tmp` nightly curation."
        ),
        "",
        "## Visual Architecture Gallery",
        "",
        "All diagrams below are deterministically regenerated from disk by `bin/os-render-docs` on every commit.",
        "",
        "### System Overview",
        "![Architecture Overview](docs/assets/00-architecture-overview.svg)",
        "",
        "### UML 2.5 Composite Structure (`cmp`)",
        "![UML Composite Structure](docs/assets/01-uml-composite-structure.svg)",
        "",
        "### UML 2.5 Activity & Swimlanes (`act`)",
        "![UML Activity Diagram](docs/assets/02-uml-activity-swimlane.svg)",
        "",
        "### UML 2.5 State Machine (`stm` — 90d Dedup, Doc Rot GC & Proposals)",
        "![UML State Machine](docs/assets/03-uml-state-machine.svg)",
        "",
        "## Interactive Local HTML Dashboard",
        "",
        (
            "Open the 100% self-contained interactive blueprint dashboard (with live SQLite telemetry, "
            "3-tab clickable UML 2.5 viewer, load simulator, 2-Tier code inspector, and one-click prompt copy deck):"
        ),
        "",
        "- Local file: [docs/dashboard/index.html](docs/dashboard/index.html)",
        "- Desktop quick launch: `os-dashboard`",
        "- Headless Linux / Docker HTTP mode: `os-dashboard --serve --port 8787`",
        "",
        "## Auto-Synced Repository Inventory",
        "",
        "<!-- AUTO-INVENTORY:START -->",
        f"- **Spec Hash:** `#{inv['spec_hash7']}` (`{inv['source_file_count']}` source files)",
        (
            f"- **Router Budget (`templates/AGENTS.router.md`):** "
            f"`{c['router_tokens']} proxy tok` (`{warn_lim} warn · {hard_lim} hard · {abs_max} abs max`, `{estimator}`) "
            f"· `{code_block_state}` · **{router_badge}**"
        ),
        (
            f"- **Rule Index (`global/rules/index.md`):** `{idx_status}` "
            f"(`{idx.get('entry_count', 0)}` entries · `{idx.get('tokens', 0)} / 350 proxy tok`)"
        ),
        "",
        "### Global Rules (`global/rules/*.md`)",
        "",
        "| Rule | File | Proxy Tokens | `delete_cond` | Summary |",
        "| --- | --- | ---: | --- | --- |",
    ]

    if inv["rules"]:
        for r in inv["rules"]:
            dc = f"`{r['delete_cond']}`" if r["delete_cond"] else "—"
            lines.append(
                f"| `{_md_escape(r['id'])}` | `{r['relpath']}` | {r['tokens']} | {dc} | {_md_escape(r['summary'])} |"
            )
    else:
        lines.append("| — | — | 0 | — | No rules detected |")

    lines.extend(
        [
            "",
            "### Rule Index & Host Templates (`global/rules/index.md`, `templates/*`)",
            "",
            "| Artifact | File | Proxy Tokens | Summary |",
            "| --- | --- | ---: | --- |",
        ]
    )
    if idx.get("exists"):
        lines.append(
            f"| `rules-index` | `{idx['relpath']}` | {idx.get('tokens', 0)} | {_md_escape(idx.get('summary', ''))} |"
        )
    else:
        lines.append("| `rules-index` | `global/rules/index.md` | 0 | Missing index file |")

    if inv["templates"]:
        for t in inv["templates"]:
            lines.append(
                f"| `{_md_escape(t['name'])}` | `{t['relpath']}` | {t['tokens']} | {_md_escape(t['summary'])} |"
            )
    else:
        lines.append("| — | — | 0 | No templates detected |")

    lines.extend(
        [
            "",
            "### Control Skills (`global/skills/*/SKILL.md`)",
            "",
            "| Skill ID | Category | Proxy Tokens | Summary |",
            "| --- | --- | ---: | --- |",
        ]
    )
    if inv["skills"]:
        for s in inv["skills"]:
            lines.append(
                f"| `{_md_escape(s['id'])}` | `{_md_escape(s['category'])}` | {s['tokens']} | {_md_escape(s['description'])} |"
            )
    else:
        lines.append("| — | — | 0 | No skills detected |")

    lines.extend(
        [
            "",
            "### Hard Gates (`gates/detectors/*.py`)",
            "",
            "| Detector | File | Summary |",
            "| --- | --- | --- |",
        ]
    )
    if inv["gates"]:
        for g in inv["gates"]:
            lines.append(
                f"| `{_md_escape(g['stem'])}` | `{g['relpath']}` | {_md_escape(g['summary'])} |"
            )
    else:
        lines.append("| — | — | No hard gates detected |")

    lines.extend(
        [
            "",
            "### Proposals (`gates/proposals/*.md`)",
            "",
            "| Proposal | Kind | File | Proxy Tokens | Summary |",
            "| --- | --- | --- | ---: | --- |",
        ]
    )
    proposals = inv.get("proposals", [])
    if proposals:
        for prop in proposals:
            lines.append(
                f"| `{_md_escape(prop['id'])}` | `{_md_escape(prop.get('kind', 'proposal'))}` "
                f"| `{prop['relpath']}` | {prop.get('tokens', 0)} | {_md_escape(prop['summary'])} |"
            )
    else:
        lines.append("| — | — | — | 0 | No non-Python gate proposals detected |")

    lines.extend(
        [
            "",
            "### CLI Executables (`bin/*`)",
            "",
            "| Command | Executable | Summary |",
            "| --- | --- | --- |",
        ]
    )
    if inv["bins"]:
        for b in inv["bins"]:
            exe = "yes" if b["executable"] else "no"
            lines.append(f"| `{_md_escape(b['name'])}` | `{exe}` | {_md_escape(b['summary'])} |")
    else:
        lines.append("| — | — | No binaries detected |")

    lines.extend(
        [
            "",
            "### Test Suite (`tests/*.py`)",
            "",
            "| Test Module | File | Lines | Summary |",
            "| --- | --- | ---: | --- |",
        ]
    )
    tests_list = inv.get("tests", [])
    if tests_list:
        for tst in tests_list:
            lines.append(
                f"| `{_md_escape(tst['stem'])}` | `{tst['relpath']}` | {tst.get('lines', 0)} | {_md_escape(tst['summary'])} |"
            )
    else:
        lines.append("| — | — | 0 | No tests detected |")

    lines.extend(
        [
            "<!-- AUTO-INVENTORY:END -->",
            "",
            "## Quickstart (v2.6 Zero-Lock-In)",
            "",
            "### 1. Bootstrap Tier 1 SSOT & Host Policy (`~/my-engineering-os`)",
            "",
            "```bash",
            "cd ~/my-engineering-os",
            "./bin/os-sync-agents --mode safe",
            "source ~/.config/engineering-os/env.sh",
            "install-scheduler",
            "```",
            "",
            "### 2. Adopt an Existing Repo (Zero Repo Writes) or Scaffold New",
            "",
            "```bash",
            "# Host-only adoption (registers canonical project_id in ~/.config/engineering-os/policy.toml; 0B repo edits)",
            "os-init-project --adopt /path/to/your-project",
            "",
            "# Optional local staged-blob pre-commit guard (preserves pre-commit.user)",
            "os-init-project --adopt --install-hook /path/to/your-project",
            "",
            "# Optional standalone scaffolding for new repositories (0 os-run refs in AGENTS.md)",
            "os-init-project --scaffold /path/to/new-project",
            "```",
            "",
            "### 3. Nightly Curation, Morning Review & Local Dashboard",
            "",
            "```bash",
            "os-curate --dry-run          # Inspect 90d candidates & stack routing (AST vs proposals)",
            "os-review status             # Inspect pending curate/* PR branches",
            "os-review apply <branch>     # Merge approved PR & rebuild global/rules/index.md",
            "os-dashboard                 # Open local dashboard (or --serve --port 8787 headless)",
            "```",
            "",
            "## CLI Cheatsheet",
            "",
            "| Command | Purpose |",
            "| --- | --- |",
            "| `os-sync-agents [--mode safe\\|replace]` | Seed `policy.toml`, symlink `~/.local/bin/*`, sync `global-base.md` + `rules-index.md` across 4 agents |",
            "| `os-init-project --adopt [dir]` | Host-only adoption in `policy.toml` (`0B` repo edits); `--install-hook` adds staged-blob guard preserving `pre-commit.user` |",
            "| `os-run [--] <cmd...>` | Selective wrapper (`OS_RUN_ACTIVE=1`), applies `policy.toml` filters & `redact()`, logs `rc != 0` to `state/events.db` |",
            "| `os-capture --hook` / `os-capture record ...` | Fail-open (`exit 0`) capture with `OS_RUN_ACTIVE=1` dedup, `policy.toml` filtering, `project_id`, and `redact()` |",
            "| `os-curate [--dry-run] [--offline]` | 2-Stage `/tmp` worktree curator: Python -> `gates/detectors/auto_*.py`, Non-Python -> scoped rule + `gates/proposals/*.md` |",
            "| `os-review status\\|diff\\|apply\\|reject` | Morning PR gate: inspect, merge (`--no-ff`), rebuild `global/rules/index.md`, or reject `curate/*` branches |",
            "| `os-render-docs [--stage\\|--check\\|--live-only]` | Deterministically regenerate SVGs, dashboard HTML, `README.md`, or refresh live DB metrics |",
            "| `os-dashboard [--serve] [--port 8787] [--no-open]` | Refresh live metrics and open/serve `docs/dashboard/index.html` |",
            "| `check-router-budget [--stdin] [--project-id ID] [file]` | Verify `500 warn / 800 hard / 1200 abs max` proxy budget (`policy.toml` bounds, ignores HTML comments, 0 code blocks) |",
            "| `install-scheduler [--status\\|--uninstall]` | Install/inspect OS-native 04:00 scheduler (`launchd` / `systemd` / `cron`) |",
            "",
        ]
    )
    return "\n".join(line.rstrip() for line in lines)
