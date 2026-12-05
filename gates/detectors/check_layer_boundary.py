#!/usr/bin/env python3
"""Hard Gate AST detector: block domain modules from importing infra, infrastructure, or adapters."""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

FORBIDDEN_LAYERS: frozenset[str] = frozenset({"infra", "infrastructure", "adapters"})
SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        "build",
        "dist",
    }
)


@dataclass(frozen=True)
class Violation:
    file: str
    line: int
    col: int
    forbidden_layer: str
    statement: str
    message: str


def _is_domain_module(py_file: Path) -> bool:
    """Return True when resolved `py_file` belongs to a `domain` package or module."""
    resolved = py_file.resolve()
    parts = list(resolved.parts[:-1]) + [resolved.stem]
    return "domain" in parts


def _iter_domain_python_files(targets: Iterable[Path]) -> tuple[list[tuple[Path, Path]], list[Violation]]:
    """Collect `(py_file, display_base)` pairs for domain modules plus missing-path errors."""
    discovered: list[tuple[Path, Path]] = []
    seen: set[Path] = set()
    errors: list[Violation] = []
    cwd = Path.cwd().resolve()

    for raw_target in targets:
        target = raw_target.resolve()
        if not target.exists():
            errors.append(
                Violation(
                    file=str(raw_target),
                    line=0,
                    col=0,
                    forbidden_layer="missing_path",
                    statement="",
                    message=f"Target path does not exist: {raw_target}",
                )
            )
            continue

        if target.is_file():
            if target.suffix == ".py" and _is_domain_module(target):
                if target not in seen:
                    seen.add(target)
                    base = cwd if target.is_relative_to(cwd) else target.parent
                    discovered.append((target, base))
            continue

        display_base = cwd if target.is_relative_to(cwd) else target
        for root_str, dirnames, filenames in os.walk(target):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            root_path = Path(root_str)
            for filename in sorted(filenames):
                if not filename.endswith(".py"):
                    continue
                candidate = (root_path / filename).resolve()
                if candidate in seen:
                    continue
                if _is_domain_module(candidate):
                    seen.add(candidate)
                    discovered.append((candidate, display_base))

    return discovered, errors


def _format_relpath(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _detect_forbidden_module_path(module_path: str | None) -> str | None:
    """Inspect dotted module path segments for forbidden layer names."""
    if not module_path:
        return None
    for segment in module_path.split("."):
        if segment in FORBIDDEN_LAYERS:
            return segment
    return None


def _has_submodule_entry(container_dir: Path, member_name: str) -> bool:
    """Return True when `container_dir` contains `<member_name>.py/.pyi` or `<member_name>/`."""
    if not container_dir.is_dir():
        return False
    return (
        (container_dir / f"{member_name}.py").is_file()
        or (container_dir / f"{member_name}.pyi").is_file()
        or (container_dir / member_name).is_dir()
    )


def _candidate_import_roots(py_file: Path, display_base: Path) -> list[Path]:
    """Build candidate import roots around `display_base` and ancestor directories of `py_file`."""
    roots: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            roots.append(rp)

    resolved_base = display_base.resolve()
    _add(resolved_base)
    cur = py_file.resolve().parent
    while True:
        _add(cur)
        if cur.name == "domain":
            _add(cur.parent)
            if cur.parent.parent != cur.parent:
                _add(cur.parent.parent)
        if cur == resolved_base or cur.parent == cur:
            break
        cur = cur.parent
    return roots


def _is_existing_absolute_submodule(
    base_module: str,
    member_name: str,
    py_file: Path,
    display_base: Path,
) -> bool:
    """Return True if `from <base_module> import <member_name>` resolves to a submodule/package on disk."""
    mod_rel = Path(*base_module.split("."))
    for root in _candidate_import_roots(py_file, display_base):
        if _has_submodule_entry(root / mod_rel, member_name):
            return True
    return False


def _resolve_relative_base_dir(py_file: Path, level: int) -> Path | None:
    """Resolve the package directory anchored by `level` leading dots (`level >= 1`)."""
    cur = py_file.resolve().parent
    for _ in range(level - 1):
        if cur.parent == cur:
            return None
        cur = cur.parent
    return cur


def _init_defines_local_symbol(init_py: Path, symbol: str) -> bool:
    """Return True when `__init__.py` binds `symbol` as a non-forbidden local definition/value."""
    try:
        tree = ast.parse(init_py.read_text(encoding="utf-8"), filename=str(init_py))
    except (OSError, SyntaxError):
        return False

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and stmt.name == symbol:
            return True
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                for node in ast.walk(target):
                    if isinstance(node, ast.Name) and node.id == symbol:
                        return True
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == symbol:
            return True
        elif isinstance(stmt, ast.ImportFrom) and _detect_forbidden_module_path(stmt.module) is None:
            for alias in stmt.names:
                bound = alias.asname or alias.name
                if bound == symbol and (alias.name not in FORBIDDEN_LAYERS or (
                    stmt.module is not None and not _has_submodule_entry(init_py.parent / Path(*stmt.module.split(".")), alias.name)
                )):
                    return True
    return False


def _is_relative_forbidden_submodule(
    level: int,
    module_name: str | None,
    member_name: str,
    py_file: Path,
) -> bool:
    """Determine whether a relative `ImportFrom` member refers to a forbidden module/package."""
    base_dir = _resolve_relative_base_dir(py_file, level)
    if base_dir is None:
        return module_name is None

    if module_name:
        target_container = base_dir / Path(*module_name.split("."))
        return _has_submodule_entry(target_container, member_name)

    # `from . import infra` / `from .. import adapters`:
    # Always a module/package unless `<base_dir>/__init__.py` defines `member_name` as a local value
    # and no `<member_name>.py` or `<member_name>/` submodule exists.
    if _has_submodule_entry(base_dir, member_name):
        return True
    init_py = base_dir / "__init__.py"
    if init_py.is_file() and _init_defines_local_symbol(init_py, member_name):
        return False
    return True


def scan_domain_file(py_file: Path, display_base: Path) -> list[Violation]:
    """Parse `py_file` with stdlib `ast` and return any layer boundary violations."""
    rel = _format_relpath(py_file, display_base)
    try:
        source = py_file.read_text(encoding="utf-8")
    except OSError as exc:
        return [
            Violation(
                file=rel,
                line=0,
                col=0,
                forbidden_layer="io_error",
                statement="",
                message=f"Unable to read domain module '{rel}': {exc}",
            )
        ]

    try:
        tree = ast.parse(source, filename=rel)
    except SyntaxError as exc:
        return [
            Violation(
                file=rel,
                line=exc.lineno or 0,
                col=exc.offset or 0,
                forbidden_layer="syntax_error",
                statement=(exc.text or "").strip(),
                message=f"Syntax error in domain module '{rel}': {exc.msg}",
            )
        ]

    violations: list[Violation] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                forbidden = _detect_forbidden_module_path(alias.name)
                if forbidden:
                    stmt = ast.get_source_segment(source, node) or f"import {alias.name}"
                    stmt_one_line = " ".join(stmt.splitlines()).strip()
                    violations.append(
                        Violation(
                            file=rel,
                            line=node.lineno,
                            col=node.col_offset,
                            forbidden_layer=forbidden,
                            statement=stmt_one_line,
                            message=(
                                f"Domain module '{rel}' must not import '{forbidden}' "
                                f"({stmt_one_line})"
                            ),
                        )
                    )
        elif isinstance(node, ast.ImportFrom):
            alias_names = [alias.name for alias in node.names]
            forbidden = _detect_forbidden_module_path(node.module)
            if forbidden is None:
                level = node.level or 0
                if level > 0:
                    for alias_name in alias_names:
                        head = alias_name.split(".")[0]
                        if head in FORBIDDEN_LAYERS and _is_relative_forbidden_submodule(
                            level, node.module, head, py_file
                        ):
                            forbidden = head
                            break
                elif node.module:
                    for alias_name in alias_names:
                        head = alias_name.split(".")[0]
                        if head in FORBIDDEN_LAYERS and _is_existing_absolute_submodule(
                            node.module, head, py_file, display_base
                        ):
                            forbidden = head
                            break

            if forbidden:
                dots = "." * (node.level or 0)
                mod_display = f"{dots}{node.module or ''}"
                fallback_stmt = f"from {mod_display} import {', '.join(alias_names)}"
                stmt = ast.get_source_segment(source, node) or fallback_stmt
                stmt_one_line = " ".join(stmt.splitlines()).strip()
                violations.append(
                    Violation(
                        file=rel,
                        line=node.lineno,
                        col=node.col_offset,
                        forbidden_layer=forbidden,
                        statement=stmt_one_line,
                        message=(
                            f"Domain module '{rel}' must not import '{forbidden}' "
                            f"({stmt_one_line})"
                        ),
                    )
                )

    violations.sort(key=lambda v: (v.file, v.line, v.col, v.statement))
    return violations


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_layer_boundary",
        description=(
            "Hard Gate AST detector blocking `domain` modules from importing "
            "`infra`, `infrastructure`, or `adapters`."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="*",
        default=["."],
        help="Files or directories to scan (default: current directory '.').",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON report to stdout.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    targets = [Path(p) for p in (args.paths or ["."])]

    domain_files, violations = _iter_domain_python_files(targets)
    for py_file, display_base in domain_files:
        violations.extend(scan_domain_file(py_file, display_base))

    ok = len(violations) == 0
    if args.as_json:
        report = {
            "gate": "check_layer_boundary",
            "ok": ok,
            "checked_domain_files": len(domain_files),
            "forbidden_layers": sorted(FORBIDDEN_LAYERS),
            "violation_count": len(violations),
            "violations": [asdict(v) for v in violations],
        }
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        if ok:
            print(
                f"[PASS] check_layer_boundary: 0 violations across "
                f"{len(domain_files)} domain file(s)."
            )
        else:
            for v in violations:
                loc = f"{v.file}:{v.line}" if v.line else v.file
                print(f"[VIOLATION] {loc}: {v.message}", file=sys.stderr)
            print(
                f"[FAIL] check_layer_boundary: {len(violations)} violation(s) across "
                f"{len(domain_files)} domain file(s).",
                file=sys.stderr,
            )

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
