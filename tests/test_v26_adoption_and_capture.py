"""Isolated stdlib unittest suite for ArousOS v2.6 zero-lock-in adoption, capture, and curation."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lib.common import (  # noqa: E402
    ABSOLUTE_MAX_TOKENS,
    DEFAULT_HARD_TOKENS,
    DEFAULT_WARN_TOKENS,
    TOKEN_ESTIMATOR_ID,
    connect_db,
    detect_git_context,
    estimate_tokens,
    load_policy,
    record_event,
    redact_sensitive_text,
    resolve_project_budget,
    resolve_project_identity,
    save_policy_atomic,
    should_ignore_capture,
    validate_router_text,
)

BIN_DIR = REPO_ROOT / "bin"


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _init_git_repo(repo_dir: Path, files: dict[str, str] | None = None, *, branch: str = "main") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    res = _git(repo_dir, "init", "-b", branch)
    if res.returncode != 0:
        _git(repo_dir, "init")
        _git(repo_dir, "checkout", "-B", branch)
    _git(repo_dir, "config", "user.name", "Test User")
    _git(repo_dir, "config", "user.email", "test@example.invalid")
    if files:
        for rel, content in files.items():
            target = repo_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    else:
        (repo_dir / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    _git(repo_dir, "add", "-A")
    commit = _git(repo_dir, "commit", "-m", "init")
    if commit.returncode != 0:
        raise RuntimeError(f"git commit failed: {commit.stderr or commit.stdout}")


def _isolated_env(
    tmp_path: Path,
    *,
    policy_path: Path | None = None,
    db_path: Path | None = None,
    os_home: Path | None = None,
    extra: dict[str, str] | None = None,
    include_bin: bool = True,
) -> dict[str, str]:
    home_dir = tmp_path / "home"
    home_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["HOME"] = str(home_dir)
    env["OS_HOME"] = str(os_home if os_home is not None else REPO_ROOT)
    env["OS_POLICY_FILE"] = str(policy_path if policy_path is not None else (tmp_path / "policy.toml"))
    env["OS_EVENTS_DB"] = str(db_path if db_path is not None else (tmp_path / "events.db"))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for var in (
        "OS_RUN_ACTIVE",
        "ORCA_BOT_DAEMON",
        "SUPERSET_BOT_RUNTIME",
        "GIT_INDEX_FILE",
        "GIT_DIR",
        "GIT_WORK_TREE",
    ):
        env.pop(var, None)
    if include_bin:
        env["PATH"] = f"{BIN_DIR}{os.pathsep}{env.get('PATH', '')}"
    if extra:
        env.update(extra)
    return env


def _snapshot_tree(root: Path) -> dict[str, tuple[str, int]]:
    snap: dict[str, tuple[str, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            if fpath.is_symlink():
                digest = hashlib.sha256(os.readlink(fpath).encode("utf-8")).hexdigest()
            else:
                digest = hashlib.sha256(fpath.read_bytes()).hexdigest()
            snap[rel] = (digest, fpath.lstat().st_mode)
    return snap


def _load_script_module(script_path: Path, module_name: str):
    loader = SourceFileLoader(module_name, str(script_path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class TestCalibratedTokenProxy(unittest.TestCase):
    """Case 1: Verify calibrated stdlib BPE-proxy token estimation and router limits."""

    def test_single_char_hangul_inflation_bug_is_fixed(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        # v2.5 matched one non-ASCII char at a time with ceil(1 * 1.25) == 2 tokens/char.
        hangul_10 = "가나다라마바사아자차"
        hangul_40 = hangul_10 * 4
        self.assertEqual(estimate_tokens(hangul_10), 11)
        self.assertLess(estimate_tokens(hangul_10), len(hangul_10) * 2)
        self.assertEqual(estimate_tokens(hangul_40), 44)
        self.assertLess(estimate_tokens(hangul_40), len(hangul_40) * 2)

    def test_10_line_korean_markdown_under_350(self) -> None:
        korean_router = "\n".join(
            [
                "# 프로젝트 라우터 (ObsidianAutomation)",
                "",
                "변경 전 `INVARIANTS.md`와 관련 노트를 먼저 확인합니다.",
                "- 검증 명령: `pytest -q` 및 `git diff --check`",
                "- 원칙: 슬라이스당 200줄 이하로 커밋하고 비밀정보를 저장하지 않습니다.",
                "- 경로 규칙: 절대 홈 경로 대신 상대 경로만 사용합니다.",
                "- 문서 동기화: 스키마 변경 시 관련 문서를 같은 PR에서 갱신합니다.",
                "- 테스트 우선: 버그 수정 전 실패하는 회귀 테스트를 먼저 작성합니다.",
                "- 참고 문서: `docs/architecture.md`",
                "- 금지 사항: 루트 라우터에 펜스 코드 블록을 넣지 않습니다.",
            ]
        )
        self.assertEqual(len(korean_router.splitlines()), 10)
        tokens = estimate_tokens(korean_router)
        self.assertLessEqual(tokens, 350)
        res = validate_router_text(korean_router)
        self.assertTrue(res["ok"])
        self.assertEqual(res["estimator"], TOKEN_ESTIMATOR_ID)

    def test_compact_orca_bots_like_router_under_450(self) -> None:
        compact_router = "\n".join(
            [
                "# Multi-Bot Workspace Router",
                "",
                "Follow these operational constraints before committing changes.",
                "",
                "## 1. Worktree & PR Scope",
                "- Develop inside isolated linked worktrees branched from `origin/main`.",
                "- Keep PR diffs concise (`<= 10` files when practical) and leave `main` clean.",
                "",
                "## 2. SemVer & README Parity",
                "- When modifying `bots/<bot>/scripts/**` or policies, bump bot version via `node scripts/bump-bot-version.mjs <bot> patch`.",
                "- Update paired `README.md` and `README.en.md` together or include an `Internal-only:` git trailer.",
                "",
                "## 3. Mandatory Pre-PR Verification",
                "- Run `node scripts/check-repo-sync.mjs --base origin/main --head HEAD`.",
                "- Run `node --test --test-concurrency=4` for affected suites.",
                "- Run `git diff --check` before staging.",
                "",
                "## 4. Safety & Context",
                "- Deploy live bots only after merging to `main` in a user session.",
                "- Never relax PR approval boundaries in `tests/policy-guardrails.test.mjs`.",
                "- References: `docs/bot-vs-cli-rules.md`, `docs/self-improvement-loop.md`, `shared/policies/`.",
            ]
        )
        tokens = estimate_tokens(compact_router)
        self.assertLessEqual(tokens, 450)
        res = validate_router_text(compact_router)
        self.assertTrue(res["ok"])
        self.assertFalse(res["warn"])

    def test_bloated_router_over_1200_and_warn_and_fence_checks(self) -> None:
        bloated = "\n".join(
            f"- Rule {i}: always execute verification suite `pytest -q` and inspect `INVARIANTS.md` before changing module_{i}.py."
            for i in range(1, 95)
        )
        self.assertGreater(estimate_tokens(bloated), 1200)
        res_bloated = validate_router_text(bloated)
        self.assertFalse(res_bloated["ok"])
        self.assertEqual(res_bloated["hard_limit"], DEFAULT_HARD_TOKENS)
        self.assertEqual(res_bloated["absolute_max"], ABSOLUTE_MAX_TOKENS)

        warn_doc = "\n".join(
            f"- Item {i}: keep module boundaries clean and run unit tests before commit."
            for i in range(1, 46)
        )
        warn_tokens = estimate_tokens(warn_doc)
        self.assertGreater(warn_tokens, DEFAULT_WARN_TOKENS)
        self.assertLessEqual(warn_tokens, DEFAULT_HARD_TOKENS)
        res_warn = validate_router_text(warn_doc)
        self.assertTrue(res_warn["ok"])
        self.assertTrue(res_warn["warn"])

        fenced = "# Router\n\n```sh\npytest -q\n```\n"
        res_fenced = validate_router_text(fenced)
        self.assertFalse(res_fenced["ok"])
        self.assertTrue(res_fenced["has_code_block"])


class TestSensitiveTextRedaction(unittest.TestCase):
    """Case 2: Verify pre-storage secret, email, and home-path redaction."""

    def test_redact_sensitive_text_covers_all_required_patterns(self) -> None:
        real_home = str(Path.home())
        fake_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEifQ.sig_part_abc123"
        raw = (
            "Authorization: Bearer top_secret_bearer_token_999\n"
            'Authorization: "quoted_auth_secret_456"\n'
            f"Bearer standalone_bearer_12345 jwt={fake_jwt}\n"
            "ghp_abcdefghijklmnopqrstuvwxyz1234\n"
            "github_pat_11ABCDEFG_0123456789abcdef\n"
            "gho_oauth_token_abcdef123456\n"
            "sk-proj-secretKeyValue123456 sk-live-abcdef123456\n"
            "AIzaSyDummyGoogleApiKey1234567890\n"
            "xoxb-1234567890-abcdef123456 AKIAIOSFODNN7EXAMPLE\n"
            "PASSWORD=super_db_password_123 API_KEY=my_env_api_key\n"
            "cli --token super_cli_tok --api-key=my_api_key_value --api-key \"quoted_key_777\"\n"
            "contact dev.owner@example.com or clone git@github.com:org/repo.git\n"
            f"path={real_home}/work/private-repo/secret.py\n"
        )
        redacted = redact_sensitive_text(raw)
        for secret in (
            "top_secret_bearer_token_999",
            "quoted_auth_secret_456",
            "standalone_bearer_12345",
            fake_jwt,
            "ghp_abcdefghijklmnopqrstuvwxyz1234",
            "github_pat_11ABCDEFG_0123456789abcdef",
            "gho_oauth_token_abcdef123456",
            "sk-proj-secretKeyValue123456",
            "sk-live-abcdef123456",
            "AIzaSyDummyGoogleApiKey1234567890",
            "xoxb-1234567890-abcdef123456",
            "AKIAIOSFODNN7EXAMPLE",
            "super_db_password_123",
            "my_env_api_key",
            "super_cli_tok",
            "my_api_key_value",
            "quoted_key_777",
            "dev.owner@example.com",
            real_home,
        ):
            self.assertNotIn(secret, redacted)

        self.assertIn("[REDACTED_TOKEN]", redacted)
        self.assertIn("[REDACTED]", redacted)
        self.assertIn("[REDACTED_EMAIL]", redacted)
        self.assertIn("~/work/private-repo/secret.py", redacted)
        self.assertIn("git@github.com:org/repo.git", redacted)

    def test_record_event_redacts_sqlite_and_live_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_home = tmp_path / "custom_home"
            fake_home.mkdir()
            db_path = tmp_path / "events.db"
            policy_path = tmp_path / "policy.toml"
            sandbox_root = tmp_path / "os_root"
            (sandbox_root / "state").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "state" / "schema.sql", sandbox_root / "state" / "schema.sql")

            with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
                for idx in range(2):
                    fp = record_event(
                        source="manual",
                        summary=(
                            f"Bearer tok_secret_abc ghp_1234567890abcdef "
                            f"dev@example.com {fake_home}/repo/app.py"
                        ),
                        severity="normal",
                        bad_snippet="curl --token cli_tok_999 --api-key=key_val_888 https://api.local",
                        good_snippet="Use sk-test-abcdef123456 from env and AIzaSySecret1234567890",
                        trace_path=f"{fake_home}/repo/src/main.py:12",
                        agent_name="manual",
                        session_id=f"sess-{idx}",
                        repo_root=sandbox_root,
                        db_path=db_path,
                        update_metrics=True,
                        cwd=tmp_path,
                        policy_path=policy_path,
                    )
                    self.assertIsNotNone(fp)

            conn = sqlite3.connect(db_path)
            row = conn.execute(
                "SELECT error_summary, bad_snippet, good_snippet, trace_path FROM events LIMIT 1"
            ).fetchone()
            conn.close()
            self.assertIsNotNone(row)
            joined_db = "\n".join(row)
            live_js = (sandbox_root / "state" / "live_metrics.js").read_text(encoding="utf-8")

            for secret in (
                "tok_secret_abc",
                "ghp_1234567890abcdef",
                "dev@example.com",
                str(fake_home),
                "cli_tok_999",
                "key_val_888",
                "sk-test-abcdef123456",
                "AIzaSySecret1234567890",
            ):
                self.assertNotIn(secret, joined_db)
                self.assertNotIn(secret, live_js)

            self.assertIn("[REDACTED_EMAIL]", joined_db)
            self.assertIn("~/repo/src/main.py:12", joined_db)
            self.assertIn("[REDACTED_EMAIL]", live_js)


class TestProjectIdentityResolution(unittest.TestCase):
    """Case 3: Verify primary checkout and linked git worktree share one project_id."""

    def test_primary_repo_and_linked_worktree_share_project_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            primary = tmp_path / "orca-sample"
            worktree = tmp_path / "orca-sample-feat-alpha"
            _init_git_repo(primary, {"README.md": "# Sample\n"}, branch="main")

            wt_res = _git(primary, "worktree", "add", "-b", "feat/alpha", str(worktree))
            self.assertEqual(wt_res.returncode, 0, msg=wt_res.stderr)

            nested = worktree / "sub" / "dir"
            nested.mkdir(parents=True)

            id_primary = resolve_project_identity(primary)
            id_wt = resolve_project_identity(worktree)
            id_nested = resolve_project_identity(nested)

            self.assertEqual(id_primary["project_id"], "orca-sample")
            self.assertEqual(id_wt["project_id"], id_primary["project_id"])
            self.assertEqual(id_nested["project_id"], id_primary["project_id"])
            self.assertEqual(id_wt["canonical_root"], id_primary["canonical_root"])
            self.assertEqual(id_primary["checkout_name"], "orca-sample")
            self.assertEqual(id_wt["checkout_name"], "orca-sample-feat-alpha")
            self.assertEqual(id_wt["git_branch"], "feat/alpha")

            ctx_pid, ctx_branch = detect_git_context(worktree)
            self.assertEqual(ctx_pid, "orca-sample")
            self.assertEqual(ctx_branch, "feat/alpha")


class TestHostPolicyEnforcement(unittest.TestCase):
    """Case 4: Verify policy.toml daemon exclusions, ignore_exit_rules, and absolute_max clamping."""

    def test_daemon_exclusion_and_ignore_exit_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_home = tmp_path / "home"
            bot_dir = fake_home / ".orca" / "bots" / "nightly-bot"
            bot_dir.mkdir(parents=True)
            normal_dir = tmp_path / "normal-proj"
            normal_dir.mkdir()

            sandbox_root = tmp_path / "os_root"
            (sandbox_root / "state").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "state" / "schema.sql", sandbox_root / "state" / "schema.sql")

            policy_path = fake_home / ".config" / "engineering-os" / "policy.toml"
            policy = load_policy(policy_path)
            saved = save_policy_atomic(policy, policy_path)
            self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(saved.parent.stat().st_mode), 0o700)

            db_path = tmp_path / "events.db"

            # 1. ORCA_BOT_DAEMON=1 env exclusion
            self.assertTrue(
                should_ignore_capture(
                    policy,
                    cwd=normal_dir,
                    env={"ORCA_BOT_DAEMON": "1"},
                    project_id="normal-proj",
                    command="node check.mjs",
                    exit_code=1,
                )
            )
            with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
                res_daemon = record_event(
                    source="hook",
                    summary="Daemon failure should be excluded",
                    repo_root=sandbox_root,
                    db_path=db_path,
                    update_metrics=False,
                    cwd=normal_dir,
                    project_id="normal-proj",
                    command="node check.mjs",
                    exit_code=1,
                    policy_path=policy_path,
                    env={"ORCA_BOT_DAEMON": "1"},
                )
                self.assertIsNone(res_daemon)

                # 2. ~/.orca/bots/** path exclusion
                self.assertTrue(
                    should_ignore_capture(
                        policy,
                        cwd=bot_dir,
                        env={},
                        project_id="nightly-bot",
                        command="node run.mjs",
                        exit_code=1,
                    )
                )
                res_path = record_event(
                    source="hook",
                    summary="Bot path failure should be excluded",
                    repo_root=sandbox_root,
                    db_path=db_path,
                    update_metrics=False,
                    cwd=bot_dir,
                    project_id="nightly-bot",
                    command="node run.mjs",
                    exit_code=1,
                    policy_path=policy_path,
                    env={},
                )
                self.assertIsNone(res_path)

            # 3. ignore_exit_rules: collect-friction.mjs --precheck exit 1 on orca-bots
            self.assertTrue(
                should_ignore_capture(
                    policy,
                    cwd=normal_dir,
                    env={},
                    project_id="orca-bots",
                    command="node scripts/collect-friction.mjs --precheck",
                    exit_code=1,
                )
            )
            self.assertFalse(
                should_ignore_capture(
                    policy,
                    cwd=normal_dir,
                    env={},
                    project_id="orca-bots",
                    command="node scripts/collect-friction.mjs --precheck",
                    exit_code=2,
                )
            )
            self.assertFalse(
                should_ignore_capture(
                    policy,
                    cwd=normal_dir,
                    env={},
                    project_id="other-repo",
                    command="node scripts/collect-friction.mjs --precheck",
                    exit_code=1,
                )
            )

            res_precheck_1 = record_event(
                source="wrapper",
                summary="collect-friction precheck idle",
                repo_root=sandbox_root,
                db_path=db_path,
                update_metrics=False,
                cwd=normal_dir,
                project_id="orca-bots",
                command="node scripts/collect-friction.mjs --precheck",
                exit_code=1,
                policy_path=policy_path,
                env={},
            )
            self.assertIsNone(res_precheck_1)
            self.assertFalse(db_path.exists())

            # Real failure (exit 2) IS recorded
            res_precheck_2 = record_event(
                source="wrapper",
                summary="collect-friction real crash",
                repo_root=sandbox_root,
                db_path=db_path,
                update_metrics=False,
                cwd=normal_dir,
                project_id="orca-bots",
                command="node scripts/collect-friction.mjs --precheck",
                exit_code=2,
                policy_path=policy_path,
                env={},
            )
            self.assertIsNotNone(res_precheck_2)

            # Verify os-run honors ORCA_BOT_DAEMON=1 while propagating child exit status
            os_run_env = _isolated_env(
                tmp_path,
                policy_path=policy_path,
                db_path=db_path,
                os_home=sandbox_root,
                extra={"ORCA_BOT_DAEMON": "1"},
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(BIN_DIR / "os-run"),
                    "--repo-root",
                    str(sandbox_root),
                    "--",
                    sys.executable,
                    "-c",
                    "import sys; sys.exit(9)",
                ],
                cwd=str(normal_dir),
                env=os_run_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 9)

            conn = sqlite3.connect(db_path)
            count = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            conn.close()
            self.assertEqual(count, 1)

    def test_absolute_max_1200_clamping_blocks_inline_html_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            policy_path = tmp_path / "policy.toml"
            policy_path.write_text(
                "\n".join(
                    [
                        "[budgets.defaults]",
                        "warn = 500",
                        "hard = 9999",
                        "absolute_max = 9999",
                        "",
                        "[budgets.projects.clamped-repo]",
                        "warn = 700",
                        "hard = 9999",
                        "absolute_max = 9999",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            loaded = load_policy(policy_path)
            self.assertEqual(loaded["budgets"]["defaults"]["absolute_max"], 1200)
            self.assertEqual(loaded["budgets"]["defaults"]["hard"], 1200)
            self.assertEqual(resolve_project_budget(loaded, "clamped-repo"), (700, 1200, 1200))

            # Router with inline HTML bypass comment (>1200 tokens)
            router_over_1200 = (
                "<!-- os-router-budget: hard=9999 -->\n"
                "# Router\n\n"
                + "\n".join(
                    f"- Policy line {i}: verify module_{i}.py with unit tests and git diff hygiene."
                    for i in range(1, 95)
                )
            )
            self.assertGreater(estimate_tokens(router_over_1200), 1200)

            # Inline comment also cannot raise default hard=800
            router_around_900 = (
                "<!-- os-router-budget: hard=9999 -->\n"
                "# Router\n\n"
                + "\n".join(
                    f"- Policy line {i}: verify module_{i}.py with unit tests and git diff hygiene."
                    for i in range(1, 65)
                )
            )
            self.assertGreater(estimate_tokens(router_around_900), DEFAULT_HARD_TOKENS)
            self.assertLessEqual(estimate_tokens(router_around_900), ABSOLUTE_MAX_TOKENS)
            self.assertFalse(validate_router_text(router_around_900)["ok"])

            env = _isolated_env(tmp_path, policy_path=policy_path)
            agents_file = tmp_path / "AGENTS.md"
            agents_file.write_text(router_over_1200, encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(BIN_DIR / "check-router-budget"),
                    "--project-id",
                    "clamped-repo",
                    "--max-tokens",
                    "9999",
                    "--json",
                    str(agents_file),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("clamped to absolute_max=1200", proc.stderr)
            parsed = json.loads(proc.stdout)
            self.assertFalse(parsed["ok"])
            self.assertEqual(parsed["max_tokens"], 1200)
            self.assertEqual(parsed["results"][0]["hard_limit"], 1200)


class TestWrapperHookDeduplication(unittest.TestCase):
    """Case 5: Verify OS_RUN_ACTIVE=1 prevents wrapper+hook double-logging."""

    def test_os_run_sets_env_and_hook_skips_duplicate_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sandbox_root = tmp_path / "os_root"
            (sandbox_root / "state").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "state" / "schema.sql", sandbox_root / "state" / "schema.sql")
            db_path = tmp_path / "events.db"
            policy_path = tmp_path / "policy.toml"
            work_repo = tmp_path / "work-repo"
            _init_git_repo(work_repo)

            env = _isolated_env(tmp_path, policy_path=policy_path, db_path=db_path, os_home=sandbox_root)
            capture_script = str(BIN_DIR / "os-capture")
            child_code = (
                "import json, os, subprocess, sys\n"
                "assert os.environ.get('OS_RUN_ACTIVE') == '1'\n"
                "payload = {'tool_name': 'Bash', 'is_error': True, 'exit_code': 3, "
                "'tool_input': {'command': 'pytest -q'}, 'tool_response': {'stderr': 'AssertionError: boom'}}\n"
                f"hook = subprocess.run([sys.executable, {capture_script!r}, '--hook', '--agent', 'claude', "
                f"'--repo-root', {str(sandbox_root)!r}], input=json.dumps(payload), text=True, check=False)\n"
                "assert hook.returncode == 0\n"
                "sys.stderr.write('AssertionError: boom\\n')\n"
                "sys.exit(3)\n"
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(BIN_DIR / "os-run"),
                    "--agent",
                    "codex",
                    "--repo-root",
                    str(sandbox_root),
                    "--",
                    sys.executable,
                    "-c",
                    child_code,
                ],
                cwd=str(work_repo),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 3, msg=proc.stderr)

            conn = sqlite3.connect(db_path)
            rows = conn.execute("SELECT source, agent_name FROM events").fetchall()
            conn.close()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], "wrapper")
            self.assertEqual(rows[0][1], "codex")

            # Also verify hook payload-level env OS_RUN_ACTIVE=1 skips duplicate, while plain hook records.
            hook_payload = {
                "tool_name": "Bash",
                "is_error": True,
                "exit_code": 2,
                "cwd": str(work_repo),
                "tool_input": {"command": "npm test"},
                "tool_response": {"stderr": "TypeError: failed"},
                "env": {"OS_RUN_ACTIVE": "1"},
            }
            p_skip = subprocess.run(
                [sys.executable, capture_script, "--hook", "--agent", "oh-my-pi", "--repo-root", str(sandbox_root)],
                input=json.dumps(hook_payload),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_skip.returncode, 0)

            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
            conn.close()

            del hook_payload["env"]
            p_record = subprocess.run(
                [sys.executable, capture_script, "--hook", "--agent", "oh-my-pi", "--repo-root", str(sandbox_root)],
                input=json.dumps(hook_payload),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_record.returncode, 0)

            conn = sqlite3.connect(db_path)
            rows = conn.execute("SELECT source, agent_name FROM events ORDER BY id").fetchall()
            conn.close()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[1], ("hook", "oh-my-pi"))


class TestProjectAdoptionAndHooks(unittest.TestCase):
    """Case 6: Verify zero-write --adopt, staged-blob hook checks, missing-tool fail-open, and uninstall."""

    def test_adopt_writes_zero_bytes_and_records_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target_repo = tmp_path / "sample-existing-repo"
            _init_git_repo(
                target_repo,
                {
                    "AGENTS.md": "# Existing Router\n\n```sh\nnpm test\n```\n",
                    "CLAUDE.md": "@AGENTS.md\n",
                    "package.json": '{"name": "sample-existing-repo", "version": "1.0.0"}\n',
                },
            )
            before_snap = _snapshot_tree(target_repo)
            policy_path = tmp_path / "policy.toml"
            env = _isolated_env(tmp_path, policy_path=policy_path)

            proc = subprocess.run(
                [sys.executable, str(BIN_DIR / "os-init-project"), "--adopt", str(target_repo), "--json"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertFalse(payload["repo_mutated"])
            self.assertEqual(payload["project_id"], "sample-existing-repo")
            self.assertEqual(payload["stack"], "nodejs")

            after_snap = _snapshot_tree(target_repo)
            self.assertEqual(before_snap, after_snap)
            self.assertEqual(_git(target_repo, "status", "--short").stdout.strip(), "")

            parsed_policy = tomllib.loads(policy_path.read_text(encoding="utf-8"))
            self.assertIn("sample-existing-repo", parsed_policy["projects"])
            proj_entry = parsed_policy["projects"]["sample-existing-repo"]
            self.assertEqual(proj_entry["stack"], "nodejs")
            self.assertEqual(proj_entry["display_name"], "sample-existing-repo")

    def test_install_hook_staged_blob_missing_tool_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            target_repo = tmp_path / "hooked-repo"
            _init_git_repo(
                target_repo,
                {"AGENTS.md": "# Repo Router\n\n- Keep concise.\n"},
            )

            marker_file = tmp_path / "user_hook_ran.txt"
            exit_code_file = tmp_path / "user_hook_exit.txt"
            exit_code_file.write_text("0", encoding="utf-8")

            hooks_dir = target_repo / ".git" / "hooks"
            hooks_dir.mkdir(parents=True, exist_ok=True)
            user_hook_script = (
                "#!/bin/sh\n"
                f'printf "ran\\n" >> "{marker_file}"\n'
                f'rc="$(cat "{exit_code_file}")"\n'
                'exit "$rc"\n'
            )
            orig_hook = hooks_dir / "pre-commit"
            orig_hook.write_text(user_hook_script, encoding="utf-8")
            os.chmod(orig_hook, 0o755)

            policy_path = tmp_path / "policy.toml"
            env = _isolated_env(tmp_path, policy_path=policy_path)

            install_proc = subprocess.run(
                [
                    sys.executable,
                    str(BIN_DIR / "os-init-project"),
                    "--adopt",
                    "--install-hook",
                    str(target_repo),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(install_proc.returncode, 0, msg=install_proc.stderr)
            self.assertTrue((hooks_dir / "pre-commit.user").is_file())
            self.assertEqual((hooks_dir / "pre-commit.user").read_text(encoding="utf-8"), user_hook_script)

            # A. Staged AGENTS.md is valid, unstaged working-tree AGENTS.md has code fence -> commit MUST pass.
            agents_path = target_repo / "AGENTS.md"
            agents_path.write_text("# Repo Router\n\n- Staged compact rule.\n", encoding="utf-8")
            self.assertEqual(_git(target_repo, "add", "AGENTS.md").returncode, 0)
            agents_path.write_text("# Repo Router\n\n```sh\necho unstaged_fence\n```\n", encoding="utf-8")
            c1 = _git(target_repo, "commit", "-m", "staged valid despite unstaged fence", env=env)
            self.assertEqual(c1.returncode, 0, msg=c1.stderr + c1.stdout)
            self.assertTrue(marker_file.exists())

            # B. Staged AGENTS.md has code fence, unstaged working-tree AGENTS.md is valid -> commit MUST fail.
            _git(target_repo, "add", "AGENTS.md")  # now fenced blob is staged
            agents_path.write_text("# Repo Router\n\n- Unstaged clean edit.\n", encoding="utf-8")
            c2 = _git(target_repo, "commit", "-m", "staged fence must fail", env=env)
            self.assertNotEqual(c2.returncode, 0)

            # Reset AGENTS.md cleanly and stage a valid change for missing-tool test.
            agents_path.write_text("# Repo Router\n\n- Valid staged update.\n", encoding="utf-8")
            self.assertEqual(_git(target_repo, "add", "AGENTS.md").returncode, 0)

            # C. Missing check-router-budget: warn & continue without early exit 0 so pre-commit.user real exit code wins.
            empty_home = tmp_path / "empty_home"
            empty_home.mkdir()
            empty_os_home = tmp_path / "empty_os_home"
            empty_os_home.mkdir()
            git_bin = shutil.which("git")
            assert git_bin is not None
            minimal_path_dirs = [str(Path(git_bin).parent), "/usr/bin", "/bin"]
            clean_path = os.pathsep.join(dict.fromkeys(minimal_path_dirs))
            no_tool_env = {
                "HOME": str(empty_home),
                "OS_HOME": str(empty_os_home),
                "PATH": clean_path,
                "OS_POLICY_FILE": str(policy_path),
            }

            marker_file.unlink(missing_ok=True)
            exit_code_file.write_text("42", encoding="utf-8")
            hook_proc = subprocess.run(
                [str(hooks_dir / "pre-commit")],
                cwd=str(target_repo),
                env=no_tool_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(hook_proc.returncode, 42)
            self.assertIn("Warning: check-router-budget not found", hook_proc.stderr)
            self.assertEqual(marker_file.read_text(encoding="utf-8"), "ran\n")

            # When pre-commit.user exits 0 under missing tool, commit succeeds with warning.
            exit_code_file.write_text("0", encoding="utf-8")
            c3 = _git(target_repo, "commit", "-m", "commit with missing tool and user hook 0", env=no_tool_env)
            self.assertEqual(c3.returncode, 0, msg=c3.stderr + c3.stdout)
            self.assertIn("Warning: check-router-budget not found", c3.stderr)

            # D. --uninstall-hook restores pre-commit.user back to pre-commit.
            uninstall_proc = subprocess.run(
                [
                    sys.executable,
                    str(BIN_DIR / "os-init-project"),
                    "--uninstall-hook",
                    str(target_repo),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(uninstall_proc.returncode, 0, msg=uninstall_proc.stderr)
            self.assertFalse((hooks_dir / "pre-commit.user").exists())
            self.assertEqual((hooks_dir / "pre-commit").read_text(encoding="utf-8"), user_hook_script)

    def test_scaffold_is_standalone_without_opt_in_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            new_repo = tmp_path / "fresh-proj"
            policy_path = tmp_path / "policy.toml"
            env = _isolated_env(tmp_path, policy_path=policy_path)

            proc = subprocess.run(
                [
                    sys.executable,
                    str(BIN_DIR / "os-init-project"),
                    "--scaffold",
                    "--repo-root",
                    str(REPO_ROOT),
                    str(new_repo),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            agents_text = (new_repo / "AGENTS.md").read_text(encoding="utf-8")
            self.assertNotIn("os-run", agents_text)
            self.assertNotIn("my-engineering-os", agents_text)
            self.assertTrue((new_repo / "CLAUDE.md").is_symlink())
            self.assertTrue((new_repo / "INVARIANTS.md").is_file())
            self.assertFalse((new_repo / ".envrc").exists())
            self.assertFalse((new_repo / ".agent" / "rules" / "00-router.md").exists())

            # Opt-in --with-envrc wraps exports in OS_HOME directory guard; --adopt rejects --with-envrc
            opt_repo = tmp_path / "opt-proj"
            proc_opt = subprocess.run(
                [
                    sys.executable,
                    str(BIN_DIR / "os-init-project"),
                    "--scaffold",
                    "--with-envrc",
                    "--with-agy-rule",
                    "--repo-root",
                    str(REPO_ROOT),
                    str(opt_repo),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_opt.returncode, 0, msg=proc_opt.stderr)
            envrc_text = (opt_repo / ".envrc").read_text(encoding="utf-8")
            self.assertIn('if [ -d "${OS_HOME:-$HOME/my-engineering-os}" ]; then', envrc_text)
            self.assertTrue((opt_repo / ".agent" / "rules" / "00-router.md").is_symlink())

            proc_bad = subprocess.run(
                [
                    sys.executable,
                    str(BIN_DIR / "os-init-project"),
                    "--adopt",
                    "--with-envrc",
                    str(opt_repo),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_bad.returncode, 0)

    def test_sync_agents_seeds_policy_and_links_rules_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fake_home = tmp_path / "home"
            fake_home.mkdir()
            sandbox = tmp_path / "os_sandbox"
            sandbox.mkdir()
            for subdir in ("bin", "global", "lib", "templates", "adapters"):
                shutil.copytree(
                    REPO_ROOT / subdir,
                    sandbox / subdir,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                )

            # Seed an existing user CLAUDE.md to verify safe mode pointer preserves user text
            claude_dir = fake_home / ".claude"
            claude_dir.mkdir()
            (claude_dir / "CLAUDE.md").write_text("# My User Rules\n", encoding="utf-8")

            env = _isolated_env(tmp_path, os_home=sandbox)
            env["HOME"] = str(fake_home)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(sandbox / "bin" / "os-sync-agents"),
                    "--repo-root",
                    str(sandbox),
                    "--home",
                    str(fake_home),
                    "--mode",
                    "safe",
                    "--skip-shell-rc",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)

            policy_file = fake_home / ".config" / "engineering-os" / "policy.toml"
            self.assertTrue(policy_file.is_file())
            self.assertEqual(stat.S_IMODE(policy_file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(policy_file.parent.stat().st_mode), 0o700)

            for agent_dir in (
                fake_home / ".claude",
                fake_home / ".codex",
                fake_home / ".omp" / "agent",
                fake_home / ".pi" / "agent",
                fake_home / ".gemini" / "antigravity",
            ):
                idx_link = agent_dir / "rules-index.md"
                self.assertTrue(idx_link.is_symlink(), msg=f"Missing rules-index.md symlink in {agent_dir}")
                self.assertEqual(idx_link.resolve(), (sandbox / "global" / "rules" / "index.md").resolve())

            claude_text = (claude_dir / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertIn("# My User Rules", claude_text)
            self.assertIn("./rules-index.md", claude_text)


class TestStackCurationReviewAndMigration(unittest.TestCase):
    """Case 7: Verify v2.5 DB migration, stack-branched os-curate, and os-review apply index regen."""

    def test_v25_db_migrates_cleanly_via_connect_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "v25_events.db"
            raw = sqlite3.connect(db_path)
            raw.executescript(
                """
                CREATE TABLE events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    source TEXT NOT NULL CHECK (source IN ('hook', 'wrapper', 'manual')),
                    agent_name TEXT NOT NULL DEFAULT 'manual',
                    host_os TEXT NOT NULL DEFAULT 'linux',
                    project_name TEXT NOT NULL DEFAULT '',
                    git_branch TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT '',
                    fingerprint TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'normal',
                    error_summary TEXT NOT NULL,
                    bad_snippet TEXT NOT NULL DEFAULT '',
                    good_snippet TEXT NOT NULL DEFAULT '',
                    trace_path TEXT NOT NULL DEFAULT '',
                    curation_state TEXT NOT NULL DEFAULT 'open'
                );
                CREATE TABLE rule_registry (
                    rule_id TEXT PRIMARY KEY,
                    tier_type TEXT NOT NULL,
                    target_file TEXT NOT NULL,
                    fingerprint TEXT NOT NULL DEFAULT '',
                    project_path TEXT NOT NULL DEFAULT '',
                    valid_from TEXT NOT NULL DEFAULT (date('now')),
                    valid_until TEXT DEFAULT '',
                    delete_cond TEXT NOT NULL DEFAULT '',
                    pr_branch TEXT NOT NULL DEFAULT ''
                );
                CREATE VIEW v_promotion_candidates AS
                SELECT
                    fingerprint,
                    'normal' AS max_severity,
                    COUNT(DISTINCT session_id || '::' || git_branch) AS distinct_hits,
                    COUNT(DISTINCT project_name) AS project_spread,
                    GROUP_CONCAT(DISTINCT agent_name) AS agents_involved,
                    GROUP_CONCAT(DISTINCT host_os) AS os_involved,
                    MAX(error_summary) AS sample_summary,
                    MAX(trace_path) AS trace_paths,
                    MAX(created_at) AS last_seen_at
                FROM events
                WHERE curation_state = 'open'
                GROUP BY fingerprint
                HAVING distinct_hits >= 2;
                INSERT INTO events (source, agent_name, project_name, git_branch, session_id, fingerprint, error_summary)
                VALUES ('manual', 'claude', 'legacy-proj', 'main', 's-1', 'err:1234567890ab', 'Legacy v2.5 event');
                INSERT INTO rule_registry (rule_id, tier_type, target_file, fingerprint)
                VALUES ('legacy-rule', 'soft_rule', 'global/rules/legacy.md', 'err:1234567890ab');
                """
            )
            raw.commit()
            raw.close()

            conn = connect_db(db_path=db_path, repo_root=REPO_ROOT, init_schema=True)
            try:
                event_cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)").fetchall()}
                reg_cols = {r["name"] for r in conn.execute("PRAGMA table_info(rule_registry)").fetchall()}
                view_cols = {r["name"] for r in conn.execute("PRAGMA table_info(v_promotion_candidates)").fetchall()}
                self.assertIn("project_id", event_cols)
                self.assertIn("project_id", reg_cols)
                self.assertIn("scope", reg_cols)
                self.assertIn("project_ids", view_cols)

                ev = conn.execute("SELECT error_summary, project_id FROM events").fetchone()
                self.assertEqual(ev["error_summary"], "Legacy v2.5 event")
                self.assertEqual(ev["project_id"], "")
                rr = conn.execute("SELECT rule_id, scope FROM rule_registry").fetchone()
                self.assertEqual(rr["rule_id"], "legacy-rule")
                self.assertEqual(rr["scope"], "global")
            finally:
                conn.close()

            # Re-connecting is idempotent
            conn2 = connect_db(db_path=db_path, repo_root=REPO_ROOT, init_schema=True)
            conn2.close()

    def test_stack_branched_curate_and_review_apply_index_regeneration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sandbox = tmp_path / "arousos-sandbox"
            sandbox.mkdir()
            for subdir in (
                "adapters",
                "bin",
                "blueprints",
                "gates",
                "global",
                "knowledge",
                "lib",
                "templates",
            ):
                shutil.copytree(
                    REPO_ROOT / subdir,
                    sandbox / subdir,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                )
            (sandbox / "state").mkdir()
            shutil.copy2(REPO_ROOT / "state" / "schema.sql", sandbox / "state" / "schema.sql")
            shutil.copy2(REPO_ROOT / ".gitignore", sandbox / ".gitignore")
            _init_git_repo(sandbox, branch="main")

            render_init = subprocess.run(
                [sys.executable, str(sandbox / "bin" / "os-render-docs"), "--repo-root", str(sandbox)],
                cwd=str(sandbox),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(render_init.returncode, 0, msg=render_init.stderr)
            _git(sandbox, "add", "-A")
            _git(sandbox, "commit", "-m", "render baseline docs")

            py_proj = tmp_path / "py-service"
            py_proj.mkdir()
            (py_proj / "pyproject.toml").write_text("[project]\nname = 'py-service'\n", encoding="utf-8")

            node_proj = tmp_path / "node-bots-sim"
            node_proj.mkdir()
            (node_proj / "package.json").write_text('{"name": "node-bots-sim"}\n', encoding="utf-8")

            db_path = tmp_path / "events.db"
            policy_path = tmp_path / "policy.toml"
            env = _isolated_env(tmp_path, policy_path=policy_path, db_path=db_path, os_home=sandbox)

            with mock.patch.dict(os.environ, {"HOME": env["HOME"], "OS_POLICY_FILE": str(policy_path)}):
                for i in range(3):
                    record_event(
                        source="wrapper",
                        summary="Avoid eval() in Python parser",
                        bad_snippet="result = eval(user_input)",
                        good_snippet="result = ast.literal_eval(user_input)",
                        trace_path="src/parser.py:42",
                        agent_name="codex",
                        session_id=f"py-sess-{i}",
                        git_branch="main",
                        project_id="py-service",
                        repo_root=sandbox,
                        db_path=db_path,
                        update_metrics=False,
                        cwd=py_proj,
                        policy_path=policy_path,
                    )
                    record_event(
                        source="hook",
                        summary="Missing --base validation in collect-friction.mjs",
                        bad_snippet="node scripts/collect-friction.mjs",
                        good_snippet="node scripts/collect-friction.mjs --base origin/main",
                        trace_path="scripts/collect-friction.mjs:18",
                        agent_name="claude",
                        session_id=f"node-sess-{i}",
                        git_branch="main",
                        project_id="node-bots-sim",
                        repo_root=sandbox,
                        db_path=db_path,
                        update_metrics=False,
                        cwd=node_proj,
                        policy_path=policy_path,
                    )

            curate_proc = subprocess.run(
                [
                    sys.executable,
                    str(sandbox / "bin" / "os-curate"),
                    "--offline",
                    "--repo-root",
                    str(sandbox),
                ],
                cwd=str(sandbox),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(curate_proc.returncode, 0, msg=curate_proc.stderr + curate_proc.stdout)

            branches = [
                b.strip()
                for b in _git(sandbox, "for-each-ref", "--format=%(refname:short)", "refs/heads/curate/").stdout.splitlines()
                if b.strip()
            ]
            self.assertEqual(len(branches), 1, msg=curate_proc.stdout)
            curate_branch = branches[0]

            tree_files = set(_git(sandbox, "ls-tree", "-r", "--name-only", curate_branch).stdout.splitlines())
            py_detectors = sorted(f for f in tree_files if f.startswith("gates/detectors/auto_") and f.endswith(".py"))
            auto_rules = sorted(f for f in tree_files if f.startswith("global/rules/auto-") and f.endswith(".md"))
            proposals = sorted(f for f in tree_files if f.startswith("gates/proposals/node-bots-sim-") and f.endswith(".md"))

            self.assertEqual(len(py_detectors), 1, msg=f"Expected 1 python AST gate, got {sorted(tree_files)}")
            self.assertEqual(len(auto_rules), 1, msg=f"Expected 1 node auto rule, got {sorted(tree_files)}")
            self.assertEqual(len(proposals), 1, msg=f"Expected 1 node proposal, got {sorted(tree_files)}")

            py_gate_src = _git(sandbox, "show", f"{curate_branch}:{py_detectors[0]}").stdout
            ast.parse(py_gate_src)

            rule_md = _git(sandbox, "show", f"{curate_branch}:{auto_rules[0]}").stdout
            self.assertIn("scope: project:node-bots-sim", rule_md)
            self.assertIn("stack: nodejs", rule_md)
            self.assertIn("needs_native_gate: true", rule_md)

            proposal_md = _git(sandbox, "show", f"{curate_branch}:{proposals[0]}").stdout
            self.assertIn("project_id: node-bots-sim", proposal_md)
            self.assertIn("stack: nodejs", proposal_md)
            self.assertIn('import test from "node:test"', proposal_md)

            apply_proc = subprocess.run(
                [
                    sys.executable,
                    str(sandbox / "bin" / "os-review"),
                    "apply",
                    curate_branch,
                    "--repo-root",
                    str(sandbox),
                ],
                cwd=str(sandbox),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(apply_proc.returncode, 0, msg=apply_proc.stderr + apply_proc.stdout)

            index_text = (sandbox / "global" / "rules" / "index.md").read_text(encoding="utf-8")
            self.assertIn("project:node-bots-sim", index_text)
            self.assertIn(auto_rules[0], index_text)
            self.assertLessEqual(estimate_tokens(index_text), 350)

            start_marker = "<!-- AUTO-RULES-INDEX:START -->"
            end_marker = "<!-- AUTO-RULES-INDEX:END -->"
            section = index_text.split(start_marker, 1)[1].split(end_marker, 1)[0]
            data_rows = [
                ln
                for ln in section.splitlines()
                if ln.strip().startswith("|")
                and not ln.strip().startswith("| Rule ID")
                and not ln.strip().startswith("| :---")
                and "| — |" not in ln
            ]
            self.assertGreaterEqual(len(data_rows), 1)
            self.assertLessEqual(len(data_rows), 25)

            check_docs = subprocess.run(
                [sys.executable, str(sandbox / "bin" / "os-render-docs"), "--repo-root", str(sandbox), "--check"],
                cwd=str(sandbox),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(check_docs.returncode, 0, msg=check_docs.stderr + check_docs.stdout)

    def test_rules_index_regeneration_caps_at_25_entries_and_350_tokens(self) -> None:
        review_mod = _load_script_module(BIN_DIR / "os-review", "os_review_mod")
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = Path(tmp) / "repo"
            rules_dir = sandbox / "global" / "rules"
            rules_dir.mkdir(parents=True)
            (rules_dir / "python-core.md").write_text("# python core\n", encoding="utf-8")

            for i in range(1, 31):
                (rules_dir / f"auto-rule-{i:02d}.md").write_text(
                    "\n".join(
                        [
                            "---",
                            f"rule_id: auto-rule-{i:02d}",
                            "scope: global" if i % 2 == 0 else f"scope: project:proj-{i:02d}",
                            "stack: python" if i % 2 == 0 else "stack: nodejs",
                            f"summary: Prevent repeated failure mode number {i:02d} across repository checks",
                            "---",
                            "",
                            f"# Auto Rule {i:02d}",
                        ]
                    ),
                    encoding="utf-8",
                )

            changed1 = review_mod._regenerate_rules_index(sandbox)
            self.assertTrue(changed1)
            changed2 = review_mod._regenerate_rules_index(sandbox)
            self.assertFalse(changed2)

            index_text = (rules_dir / "index.md").read_text(encoding="utf-8")
            self.assertLessEqual(estimate_tokens(index_text), 350)
            section = index_text.split("<!-- AUTO-RULES-INDEX:START -->", 1)[1].split(
                "<!-- AUTO-RULES-INDEX:END -->", 1
            )[0]
            data_rows = [
                ln
                for ln in section.splitlines()
                if ln.strip().startswith("|")
                and not ln.strip().startswith("| Rule ID")
                and not ln.strip().startswith("| :---")
            ]
            self.assertGreater(len(data_rows), 0)
            self.assertLessEqual(len(data_rows), 25)


if __name__ == "__main__":
    unittest.main()
