"""Stdlib unittest suite for 10-efficiency-audit skill and os-efficiency-check CLI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lib.common import (  # noqa: E402
    connect_db,
    estimate_tokens,
    load_policy,
    resolve_project_identity,
    save_policy_atomic,
    should_ignore_capture,
)

EFF_BIN = REPO_ROOT / "bin" / "os-efficiency-check"
SYNC_BIN = REPO_ROOT / "bin" / "os-sync-agents"
INIT_BIN = REPO_ROOT / "bin" / "os-init-project"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _add_pr_commit(repo_dir: Path, pr_num: int, rel_file: str, lines: int, *, label_tag: str = "") -> None:
    target = repo_dir / rel_file
    target.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"line_{pr_num}_{i} = {i}" for i in range(lines)) + "\n"
    target.write_text(body, encoding="utf-8")
    res = _git(repo_dir, "add", "-A")
    assert res.returncode == 0, res.stderr
    msg = f"feat: change {pr_num}{label_tag} (#{pr_num})"
    cm = _git(repo_dir, "commit", "-m", msg)
    assert cm.returncode == 0, cm.stderr


def _init_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.name", "Test User")
    _git(repo_dir, "config", "user.email", "test@example.invalid")
    (repo_dir / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
    _git(repo_dir, "add", "-A")
    cm = _git(repo_dir, "commit", "-m", "init")
    assert cm.returncode == 0, cm.stderr


class TestEfficiencyAuditIntegration(unittest.TestCase):
    def test_skill_budget_and_references_exist(self) -> None:
        skill_dir = REPO_ROOT / "global" / "skills" / "10-efficiency-audit"
        skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(estimate_tokens(skill_md), 550)
        self.assertIn("references/prompt-pack.md", skill_md)
        self.assertIn("references/audit-packet.schema.json", skill_md)

        prompt_pack = (skill_dir / "references" / "prompt-pack.md").read_text(encoding="utf-8")
        self.assertIn("Prompt 1", prompt_pack)
        self.assertIn("Prompt 2", prompt_pack)
        self.assertIn("Prompt 3", prompt_pack)
        self.assertNotIn("/Users/", prompt_pack)

        schema = json.loads((skill_dir / "references" / "audit-packet.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], "arousos.efficiency.packet.v1")

    def test_policy_defaults_and_precheck_ignore_rule(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            policy_path = tmp_path / "policy.toml"
            policy = load_policy(policy_path)
            eff = policy["efficiency_audit"]
            self.assertTrue(eff["enabled"])
            self.assertEqual(eff["pr_threshold"], 20)
            self.assertEqual(eff["min_changed_lines"], 300)
            self.assertEqual(eff["min_interval_days"], 7)
            self.assertEqual(eff["suppress_days"], 30)
            self.assertIn("perf-followup", eff["exclude_labels"])
            self.assertIn("eff", eff["exclude_branch_prefixes"])
            self.assertTrue(any("O" in p and "Y" in p for p in eff["exclude_title_patterns"]))
            save_policy_atomic(policy, policy_path)
            reloaded = load_policy(policy_path)
            self.assertEqual(reloaded["efficiency_audit"]["pr_threshold"], 20)
            self.assertEqual(reloaded["efficiency_audit"]["min_interval_days"], 7)
            self.assertTrue(
                should_ignore_capture(
                    reloaded,
                    cwd=tmp_path,
                    project_id="yeobaek-inn-defense",
                    command="python3 ~/my-engineering-os/bin/os-efficiency-check --precheck",
                    exit_code=1,
                )
            )

    def test_os_sync_agents_links_10th_skill_and_bin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sandbox = tmp_path / "repo_sandbox"
            for sub in ("bin", "global", "lib", "templates", "adapters"):
                shutil.copytree(REPO_ROOT / sub, sandbox / sub)
            home_dir = tmp_path / "home"
            home_dir.mkdir(parents=True)
            # Pre-create ~/.claude/skills with an existing external skill to test safe-merge mode
            existing_skill = home_dir / ".claude" / "skills" / "custom-user-skill"
            existing_skill.mkdir(parents=True)
            (existing_skill / "SKILL.md").write_text("# custom\n", encoding="utf-8")

            res = subprocess.run(
                [sys.executable, str(sandbox / "bin" / "os-sync-agents"), "--repo-root", str(sandbox), "--home", str(home_dir), "--mode", "safe", "--skip-shell-rc", "--quiet"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((home_dir / ".local" / "bin" / "os-efficiency-check").is_symlink())
            self.assertTrue(existing_skill.is_dir())
            self.assertTrue((home_dir / ".claude" / "skills" / "10-efficiency-audit").is_symlink())
            for agent_skills in (
                home_dir / ".claude" / "skills" / "10-efficiency-audit" / "SKILL.md",
                home_dir / ".codex" / "skills" / "10-efficiency-audit" / "SKILL.md",
                home_dir / ".omp" / "agent" / "skills" / "10-efficiency-audit" / "SKILL.md",
                home_dir / ".gemini" / "antigravity" / "skills" / "10-efficiency-audit" / "SKILL.md",
            ):
                self.assertTrue(agent_skills.is_file(), f"Missing skill file at {agent_skills}")
            seeded_policy = load_policy(home_dir / ".config" / "engineering-os" / "policy.toml")
            self.assertEqual(seeded_policy["efficiency_audit"]["pr_threshold"], 20)
            self.assertEqual(seeded_policy["efficiency_audit"]["min_interval_days"], 7)

            # Verify upgrading an existing v2.6 policy.toml merges [efficiency_audit] and exit-1 ignore rule without dropping existing rules
            legacy_home = tmp_path / "legacy_home"
            legacy_cfg = legacy_home / ".config" / "engineering-os"
            legacy_cfg.mkdir(parents=True)
            legacy_policy = legacy_cfg / "policy.toml"
            legacy_policy.write_text(
                '[capture]\n'
                'exclude_paths = ["~/.orca/bots/**"]\n'
                '[[capture.ignore_exit_rules]]\n'
                'project_id = "orca-bots"\n'
                'command_regex = "collect-friction\\\\.mjs.*--precheck"\n'
                'exit_codes = [1]\n'
                '[projects.my_app]\n'
                'canonical_root = "~/work/my_app"\n',
                encoding="utf-8",
            )
            up = subprocess.run(
                [sys.executable, str(sandbox / "bin" / "os-sync-agents"), "--repo-root", str(sandbox), "--home", str(legacy_home), "--mode", "safe", "--skip-shell-rc", "--quiet"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(up.returncode, 0, up.stderr)
            upgraded = load_policy(legacy_policy)
            self.assertEqual(upgraded["efficiency_audit"]["pr_threshold"], 20)
            self.assertEqual(upgraded["efficiency_audit"]["min_interval_days"], 7)
            self.assertIn("my_app", upgraded["projects"])
            self.assertTrue(
                should_ignore_capture(
                    upgraded,
                    cwd=tmp_path,
                    project_id="my_app",
                    command="python3 ~/my-engineering-os/bin/os-efficiency-check --precheck",
                    exit_code=1,
                )
            )

    def test_ten_pr_watermark_noise_filter_packet_and_suppress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home_dir = tmp_path / "home"
            home_dir.mkdir(parents=True)
            sample_repo = tmp_path / "sample-app"
            _init_repo(sample_repo)

            policy_path = home_dir / ".config" / "engineering-os" / "policy.toml"
            db_path = tmp_path / "events.db"
            env = os.environ.copy()
            env["HOME"] = str(home_dir)
            env["OS_POLICY_FILE"] = str(policy_path)
            env["OS_EVENTS_DB"] = str(db_path)

            # Create schema DB + adopt repo with 0B repo mutations
            conn = connect_db(db_path=db_path, repo_root=REPO_ROOT, init_schema=True)
            conn.close()
            adopt = subprocess.run(
                [sys.executable, str(INIT_BIN), "--adopt", str(sample_repo), "--json"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(adopt.returncode, 0, adopt.stderr)
            pid = resolve_project_identity(sample_repo)["project_id"]

            # Initialize baseline watermark
            init_wm = subprocess.run(
                [sys.executable, str(EFF_BIN), "--init-watermarks", "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(init_wm.returncode, 0, init_wm.stderr)

            # Backdate last_audited_at by 8 days so the default 7-day cooldown has elapsed
            eight_days_ago = (datetime.now(timezone.utc) - timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
            wconn = sqlite3.connect(str(db_path))
            wconn.execute("UPDATE efficiency_watermarks SET last_audited_at = ? WHERE project_id = ?", (eight_days_ago, pid))
            wconn.commit()
            wconn.close()

            # Add 19 qualifying PRs (>=300 lines) + 3 small noise PRs (<300 lines) + 1 skipped self PR
            for idx in range(1, 20):
                _add_pr_commit(sample_repo, idx, f"src/mod_{idx}.py", 320 if idx > 1 else 540)
            for idx in range(20, 23):
                _add_pr_commit(sample_repo, idx, f"docs/tiny_{idx}.md", 25)
            _add_pr_commit(sample_repo, 23, "docs/audit.md", 400, label_tag=" [efficiency-audit-skip]")

            # Only 19 qualifying PRs -> precheck must exit 1 (0 LLM tokens!)
            pre1 = subprocess.run(
                [sys.executable, str(EFF_BIN), "--precheck", "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(pre1.returncode, 1, pre1.stdout + pre1.stderr)

            status1 = subprocess.run(
                [sys.executable, str(EFF_BIN), "--json", "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(status1.returncode, 0, status1.stderr)
            s_data = json.loads(status1.stdout)
            entry = s_data["projects"][0]
            self.assertEqual(entry["qualifying_pr_count"], 19)
            self.assertEqual(entry["noise_skipped_count"], 0)
            self.assertEqual(entry["excluded_count"], 4)
            self.assertFalse(entry["triggered"])

            # Add 20th qualifying PR (#24 >= 300 lines) as a true 2-parent merge commit -> precheck MUST exit 0 + hotspot_files populated + <= 12KB!
            _git(sample_repo, "checkout", "-b", "feat/merge-hotspot-test")
            mod1 = sample_repo / "src" / "mod_1.py"
            mod1.write_text("\n".join(f"merge_line_{i} = {i}" for i in range(560)) + "\n", encoding="utf-8")
            mod19 = sample_repo / "src" / "mod_19.py"
            mod19.write_text("\n".join(f"merge_line_{i} = {i}" for i in range(340)) + "\n", encoding="utf-8")
            _git(sample_repo, "add", "-A")
            _git(sample_repo, "commit", "-m", "work on feature branch")
            _git(sample_repo, "checkout", "main")
            mr = _git(sample_repo, "merge", "--no-ff", "feat/merge-hotspot-test", "-m", "Merge pull request #24 from org/feat-hotspot")
            self.assertEqual(mr.returncode, 0, mr.stderr)

            # Also merge an out-of-order lower PR number (#5) after #24 -> watermark is still at init, so total qualifying becomes 21
            _add_pr_commit(sample_repo, 5, "src/out_of_order.py", 350)

            pre2 = subprocess.run(
                [sys.executable, str(EFF_BIN), "--precheck", "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(pre2.returncode, 0, pre2.stderr)
            self.assertLessEqual(len(pre2.stdout.encode("utf-8")), 12288)
            packet_out = json.loads(pre2.stdout)
            self.assertEqual(packet_out["triggered_projects"], [pid])
            pkt = packet_out["projects"][0]["packet"]
            self.assertEqual(pkt["recommended_lane"]["model"], "gemini-4-neon-high")
            self.assertEqual(pkt["recommended_lane"]["effort"], "high")
            self.assertEqual(pkt["recommended_lane"]["fanout"], "4-stream")
            self.assertGreaterEqual(pkt["delta_code_lines"], 5000)
            self.assertTrue(any(m["file"] == "src/mod_1.py" for m in pkt["monoliths_gt_500l"]))
            self.assertTrue(any(h["file"] == "src/mod_19.py" for h in pkt["hotspot_files"]))
            self.assertTrue(all(str(home_dir) not in pre2.stdout for _ in [1]))

            # Mark audited at explicit PR #24 (higher number) while SHA is BEFORE an out-of-order #5 commit
            _mark_base = _git(sample_repo, "rev-parse", "HEAD~1").stdout.strip()
            mark_mid = subprocess.run(
                [sys.executable, str(EFF_BIN), "--mark-audited", pid, "--pr", "24", "--sha", _mark_base],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(mark_mid.returncode, 0, mark_mid.stderr)
            st_ooo = subprocess.run(
                [sys.executable, str(EFF_BIN), "--json", "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(st_ooo.returncode, 0, st_ooo.stderr)
            self.assertEqual(json.loads(st_ooo.stdout)["projects"][0]["qualifying_pr_count"], 1)

            # Mark audited to current HEAD -> watermark resets count to 0 -> precheck exits 1
            mark = subprocess.run(
                [sys.executable, str(EFF_BIN), "--mark-audited", pid, "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(mark.returncode, 0, mark.stderr)
            pre3 = subprocess.run(
                [sys.executable, str(EFF_BIN), "--precheck", "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(pre3.returncode, 1)

            # Suppress 30d blocks triggering even with another 20 PRs
            sup = subprocess.run(
                [sys.executable, str(EFF_BIN), "--suppress", pid, "--days", "30", "--reason", "owner_skip"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(sup.returncode, 0, sup.stderr)
            for idx in range(25, 45):
                _add_pr_commit(sample_repo, idx, f"src/extra_{idx}.py", 320)
            pre4 = subprocess.run(
                [sys.executable, str(EFF_BIN), "--precheck", "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(pre4.returncode, 1)

    def _setup_sandbox(self, tmp_path: Path, *, pr_threshold: int = 20, min_interval_days: int = 7) -> tuple[Path, Path, Path, dict[str, str], str]:
        home_dir = tmp_path / "home"
        home_dir.mkdir(parents=True, exist_ok=True)
        sample_repo = tmp_path / "sample-app"
        _init_repo(sample_repo)
        policy_path = home_dir / ".config" / "engineering-os" / "policy.toml"
        db_path = tmp_path / "events.db"
        env = os.environ.copy()
        env["HOME"] = str(home_dir)
        env["OS_POLICY_FILE"] = str(policy_path)
        env["OS_EVENTS_DB"] = str(db_path)
        conn = connect_db(db_path=db_path, repo_root=REPO_ROOT, init_schema=True)
        conn.close()
        adopt = subprocess.run(
            [sys.executable, str(INIT_BIN), "--adopt", str(sample_repo), "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(adopt.returncode, 0, adopt.stderr)
        policy = load_policy(policy_path)
        policy["efficiency_audit"]["pr_threshold"] = pr_threshold
        policy["efficiency_audit"]["min_interval_days"] = min_interval_days
        save_policy_atomic(policy, policy_path)
        pid = resolve_project_identity(sample_repo)["project_id"]
        return sample_repo, policy_path, db_path, env, pid

    def test_readonly_precheck_and_json_zero_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sample_repo, _policy_path, db_path, env, pid = self._setup_sandbox(tmp_path)

            # Case 1: Missing DB path inside non-existent subdir -> no file or dir created
            missing_db = tmp_path / "never_created" / "events.db"
            env_missing = {**env, "OS_EVENTS_DB": str(missing_db)}
            pre_m = subprocess.run([sys.executable, str(EFF_BIN), "--precheck", "--offline"], env=env_missing, capture_output=True, text=True, check=False)
            self.assertEqual(pre_m.returncode, 1)
            js_m = subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env_missing, capture_output=True, text=True, check=False)
            self.assertEqual(js_m.returncode, 0, js_m.stderr)
            self.assertFalse(missing_db.exists())
            self.assertFalse(missing_db.parent.exists())
            data_m = json.loads(js_m.stdout)
            self.assertEqual(data_m["projects"][0]["watermark"]["last_audited_pr"], 0)
            self.assertEqual(data_m["projects"][0]["packet"]["events_db_summary"]["open_events"], 0)

            # Case 2: Existing DB without efficiency_watermarks table -> clean default, zero writes
            bare_db = tmp_path / "bare.db"
            c = sqlite3.connect(str(bare_db))
            c.execute("CREATE TABLE dummy (id INTEGER PRIMARY KEY)")
            c.commit()
            c.close()
            before_bare = (bare_db.stat().st_mtime_ns, bare_db.stat().st_size)
            env_bare = {**env, "OS_EVENTS_DB": str(bare_db)}
            js_b = subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env_bare, capture_output=True, text=True, check=False)
            self.assertEqual(js_b.returncode, 0, js_b.stderr)
            self.assertEqual((bare_db.stat().st_mtime_ns, bare_db.stat().st_size), before_bare)
            self.assertFalse(Path(f"{bare_db}-wal").exists())
            self.assertFalse(Path(f"{bare_db}-shm").exists())
            self.assertEqual(json.loads(js_b.stdout)["projects"][0]["watermark"]["last_audited_pr"], 0)

            # Case 3: Existing DB with watermark table -> read-only leaves mtime/size untouched
            init_wm = subprocess.run([sys.executable, str(EFF_BIN), "--init-watermarks", "--offline"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(init_wm.returncode, 0, init_wm.stderr)
            wal_path = Path(f"{db_path}-wal")
            shm_path = Path(f"{db_path}-shm")
            snap_before = (
                db_path.stat().st_mtime_ns,
                db_path.stat().st_size,
                wal_path.stat().st_mtime_ns if wal_path.exists() else None,
                wal_path.stat().st_size if wal_path.exists() else None,
                shm_path.exists(),
            )
            pre_ro = subprocess.run([sys.executable, str(EFF_BIN), "--precheck", "--offline"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(pre_ro.returncode, 1)
            js_ro = subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(js_ro.returncode, 0, js_ro.stderr)
            snap_after = (
                db_path.stat().st_mtime_ns,
                db_path.stat().st_size,
                wal_path.stat().st_mtime_ns if wal_path.exists() else None,
                wal_path.stat().st_size if wal_path.exists() else None,
                shm_path.exists(),
            )
            self.assertEqual(snap_after, snap_before)
            self.assertEqual(json.loads(js_ro.stdout)["projects"][0]["project_id"], pid)

    def test_monotonic_watermark_rejects_rewind_unless_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _sample_repo, _policy_path, _db_path, env, pid = self._setup_sandbox(tmp_path)

            m1 = subprocess.run([sys.executable, str(EFF_BIN), "--mark-audited", pid, "--pr", "50", "--sha", "abc123"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(m1.returncode, 0, m1.stderr)

            rewind = subprocess.run([sys.executable, str(EFF_BIN), "--mark-audited", pid, "--pr", "40", "--sha", "def456"], env=env, capture_output=True, text=True, check=False)
            self.assertNotEqual(rewind.returncode, 0)
            err = json.loads(rewind.stderr)
            self.assertFalse(err["ok"])
            self.assertIn("40", err["error"])
            self.assertIn("50", err["error"])

            st = json.loads(subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env, capture_output=True, text=True, check=True).stdout)
            self.assertEqual(st["projects"][0]["watermark"]["last_audited_pr"], 50)

            forced = subprocess.run([sys.executable, str(EFF_BIN), "--mark-audited", pid, "--pr", "40", "--sha", "def456", "--force"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertEqual(json.loads(forced.stdout)["watermark"]["last_audited_pr"], 40)

    def test_seven_day_cooldown_blocks_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sample_repo, _policy_path, db_path, env, pid = self._setup_sandbox(tmp_path, pr_threshold=2, min_interval_days=7)
            subprocess.run([sys.executable, str(EFF_BIN), "--init-watermarks", "--offline"], env=env, capture_output=True, text=True, check=True)
            _add_pr_commit(sample_repo, 1, "src/a.py", 350)
            _add_pr_commit(sample_repo, 2, "src/b.py", 350)

            pre = subprocess.run([sys.executable, str(EFF_BIN), "--precheck", "--offline"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(pre.returncode, 1)

            js = json.loads(subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env, capture_output=True, text=True, check=True).stdout)
            entry = js["projects"][0]
            self.assertEqual(entry["status"], "cooldown")
            self.assertFalse(entry["triggered"])
            self.assertTrue(entry["next_eligible_at"])

            # Backdate past 7 days -> triggers
            old = (datetime.now(timezone.utc) - timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
            c = sqlite3.connect(str(db_path))
            c.execute("UPDATE efficiency_watermarks SET last_audited_at = ? WHERE project_id = ?", (old, pid))
            c.commit()
            c.close()
            pre_after = subprocess.run([sys.executable, str(EFF_BIN), "--precheck", "--offline"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(pre_after.returncode, 0, pre_after.stderr)

    def test_self_feeding_and_non_code_prs_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sample_repo, _policy_path, _db_path, env, _pid = self._setup_sandbox(tmp_path, pr_threshold=1, min_interval_days=0)
            subprocess.run([sys.executable, str(EFF_BIN), "--init-watermarks", "--offline"], env=env, capture_output=True, text=True, check=True)

            # Self-feeding / title-excluded PRs (all >=300 prod lines)
            for num, title in (
                (101, "feat: fix Y-P0-1 runner (#101)"),
                (102, "perf: eff478 optimize (#102)"),
                (103, "test: add unit tests (#103)"),
                (104, "docs(readme): update docs (#104)"),
                (105, "feat: O-P0-3 cleanup (#105)"),
            ):
                p = sample_repo / "src" / f"skip_{num}.py"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("\n".join(f"x_{i} = {i}" for i in range(350)) + "\n", encoding="utf-8")
                _git(sample_repo, "add", "-A")
                self.assertEqual(_git(sample_repo, "commit", "-m", title).returncode, 0)

            # 100% non-code PR (tests, data json, docs md, assets res)
            for rel in ("tests/test_big.py", "data/big.json", "docs/big.md", "assets/big.res"):
                fp = sample_repo / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text("x\n" * 350, encoding="utf-8")
            _git(sample_repo, "add", "-A")
            self.assertEqual(_git(sample_repo, "commit", "-m", "chore: non-code bundle (#106)").returncode, 0)

            # Mixed PR where only 50 lines are prod code (< 300) and 400 lines are JSON -> noise_skipped
            (sample_repo / "data" / "more.json").write_text("{}\n" * 400, encoding="utf-8")
            (sample_repo / "src" / "tiny.py").write_text("a = 1\n" * 50, encoding="utf-8")
            _git(sample_repo, "add", "-A")
            self.assertEqual(_git(sample_repo, "commit", "-m", "feat: mixed small (#107)").returncode, 0)

            # Genuine prod code PR inside `asset-studio/` (MUST NOT be skipped by `assets` exact segment!)
            _add_pr_commit(sample_repo, 108, "asset-studio/src/app.ts", 350)

            js = json.loads(subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env, capture_output=True, text=True, check=True).stdout)
            entry = js["projects"][0]
            self.assertEqual(entry["qualifying_pr_count"], 1)
            self.assertEqual(entry["excluded_count"], 6)
            self.assertEqual(entry["noise_skipped_count"], 1)
            self.assertEqual(entry["packet"]["delta_code_lines"], 350)

    def test_metric_integrity_and_gitignored_dist_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sample_repo, _policy_path, _db_path, env, _pid = self._setup_sandbox(tmp_path, pr_threshold=1, min_interval_days=0)
            subprocess.run([sys.executable, str(EFF_BIN), "--init-watermarks", "--offline"], env=env, capture_output=True, text=True, check=True)

            # Add non-prod monoliths that must be excluded from LOC/monoliths/hotspots
            for rel in (
                "data/big.json",
                "scenes/a.res",
                "docs/a.md",
                "web/index.html",
                "tests/big_test.py",
                "generated/gen.py",
                "assets/raw.ts",
                "src/types.d.ts",
                "src/lib.min.js",
                "src/auto.generated.gd",
            ):
                fp = sample_repo / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text("line\n" * 600, encoding="utf-8")
            (sample_repo / "src" / "real.py").write_text("x = 1\n" * 120, encoding="utf-8")
            (sample_repo / "asset-studio" / "src").mkdir(parents=True, exist_ok=True)
            (sample_repo / "asset-studio" / "src" / "editor.ts").write_text("export const x = 1;\n" * 520, encoding="utf-8")
            (sample_repo / ".gitignore").write_text("/dist/\n", encoding="utf-8")
            # Tracked bundle artifact (NOT gitignored)
            tracked_js = sample_repo / "pkg" / "dist" / "assets" / "tracked.js"
            tracked_js.parent.mkdir(parents=True, exist_ok=True)
            tracked_js.write_text("a" * 2048, encoding="utf-8")
            _git(sample_repo, "add", "-A")
            # Gitignored stale dist artifact
            stale_js = sample_repo / "dist" / "assets" / "stale.js"
            stale_js.parent.mkdir(parents=True, exist_ok=True)
            stale_js.write_text("b" * 102400, encoding="utf-8")
            _git(sample_repo, "add", "-A")
            self.assertEqual(_git(sample_repo, "commit", "-m", "feat: metrics fixture (#201)").returncode, 0)

            js = json.loads(subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env, capture_output=True, text=True, check=True).stdout)
            pkt = js["projects"][0]["packet"]
            self.assertEqual(pkt["total_tracked_loc"], 640)
            self.assertEqual(pkt["monolith_count_gt_500l"], 1)
            self.assertEqual(pkt["monoliths_gt_500l"][0]["file"], "asset-studio/src/editor.ts")
            bundle_files = [b["file"] for b in pkt["bundle_assets_kb"]]
            self.assertIn("pkg/dist/assets/tracked.js", bundle_files)
            self.assertNotIn("dist/assets/stale.js", bundle_files)
            hotspot_files = [h["file"] for h in pkt["hotspot_files"]]
            self.assertEqual(set(hotspot_files), {"src/real.py", "asset-studio/src/editor.ts"})

    def test_fanout_uses_pr_delta_not_total_repo_loc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sample_repo, _policy_path, _db_path, env, _pid = self._setup_sandbox(tmp_path, pr_threshold=1, min_interval_days=0)
            # Base repo has 6,000 tracked prod LOC and 10 monoliths BEFORE watermark
            for i in range(10):
                p = sample_repo / "src" / f"base_{i}.py"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(f"val_{i} = {i}\n" * 600, encoding="utf-8")
            _git(sample_repo, "add", "-A")
            self.assertEqual(_git(sample_repo, "commit", "-m", "chore: baseline monoliths").returncode, 0)
            subprocess.run([sys.executable, str(EFF_BIN), "--init-watermarks", "--offline"], env=env, capture_output=True, text=True, check=True)

            # Small delta PR (400 lines) -> MUST be single-worker despite >=5000 repo LOC and >=5 monoliths
            _add_pr_commit(sample_repo, 301, "src/delta_small.py", 400)
            js1 = json.loads(subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env, capture_output=True, text=True, check=True).stdout)
            pkt1 = js1["projects"][0]["packet"]
            self.assertGreaterEqual(pkt1["total_tracked_loc"], 5000)
            self.assertEqual(pkt1["delta_code_lines"], 400)
            self.assertEqual(pkt1["recommended_lane"]["fanout"], "single-worker")

            # Add large delta PR (4,700 lines) -> total delta 5,100 >= 5,000 -> MUST be 4-stream
            _add_pr_commit(sample_repo, 302, "src/delta_large.py", 4700)
            js2 = json.loads(subprocess.run([sys.executable, str(EFF_BIN), "--json", "--offline"], env=env, capture_output=True, text=True, check=True).stdout)
            pkt2 = js2["projects"][0]["packet"]
            self.assertEqual(pkt2["delta_code_lines"], 5100)
            self.assertEqual(pkt2["recommended_lane"]["fanout"], "4-stream")


if __name__ == "__main__":
    unittest.main()
