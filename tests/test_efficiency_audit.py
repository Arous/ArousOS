"""Stdlib unittest suite for 10-efficiency-audit skill and os-efficiency-check CLI."""

from __future__ import annotations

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
            self.assertEqual(eff["pr_threshold"], 10)
            self.assertEqual(eff["min_changed_lines"], 300)
            self.assertEqual(eff["suppress_days"], 30)
            save_policy_atomic(policy, policy_path)
            reloaded = load_policy(policy_path)
            self.assertEqual(reloaded["efficiency_audit"]["pr_threshold"], 10)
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
            self.assertEqual(seeded_policy["efficiency_audit"]["pr_threshold"], 10)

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
            self.assertEqual(upgraded["efficiency_audit"]["pr_threshold"], 10)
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

            # Add 9 qualifying PRs (>=300 lines) + 3 small noise PRs (<300 lines) + 1 skipped self PR
            for idx in range(1, 10):
                _add_pr_commit(sample_repo, idx, f"src/mod_{idx}.py", 320 if idx > 1 else 540)
            for idx in range(10, 13):
                _add_pr_commit(sample_repo, idx, f"docs/tiny_{idx}.md", 25)
            _add_pr_commit(sample_repo, 13, "docs/audit.md", 400, label_tag=" [efficiency-audit-skip]")

            # Only 9 qualifying PRs -> precheck must exit 1 (0 LLM tokens!)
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
            self.assertEqual(entry["qualifying_pr_count"], 9)
            self.assertEqual(entry["noise_skipped_count"], 3)
            self.assertEqual(entry["excluded_count"], 1)
            self.assertFalse(entry["triggered"])

            # Add 10th qualifying PR (#14 >= 300 lines) as a true 2-parent merge commit -> precheck MUST exit 0 + hotspot_files populated + <= 12KB!
            _git(sample_repo, "checkout", "-b", "feat/merge-hotspot-test")
            mod1 = sample_repo / "src" / "mod_1.py"
            mod1.write_text("\n".join(f"merge_line_{i} = {i}" for i in range(560)) + "\n", encoding="utf-8")
            _git(sample_repo, "add", "-A")
            _git(sample_repo, "commit", "-m", "work on feature branch")
            _git(sample_repo, "checkout", "main")
            mr = _git(sample_repo, "merge", "--no-ff", "feat/merge-hotspot-test", "-m", "Merge pull request #14 from org/feat-hotspot")
            self.assertEqual(mr.returncode, 0, mr.stderr)

            # Also merge an out-of-order lower PR number (#5) after #14 -> watermark is still at init, so total qualifying becomes 11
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
            self.assertTrue(any(m["file"] == "src/mod_1.py" for m in pkt["monoliths_gt_500l"]))
            self.assertTrue(any(h["file"] == "src/mod_1.py" for h in pkt["hotspot_files"]))
            self.assertTrue(all(str(home_dir) not in pre2.stdout for _ in [1]))

            # Mark audited at explicit PR #14 (higher number) while SHA is BEFORE an out-of-order #5 commit
            _mark_base = _git(sample_repo, "rev-parse", "HEAD~1").stdout.strip()
            mark_mid = subprocess.run(
                [sys.executable, str(EFF_BIN), "--mark-audited", pid, "--pr", "14", "--sha", _mark_base],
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

            # Suppress 30d blocks triggering even with another 10 PRs
            sup = subprocess.run(
                [sys.executable, str(EFF_BIN), "--suppress", pid, "--days", "30", "--reason", "owner_skip"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(sup.returncode, 0, sup.stderr)
            for idx in range(15, 25):
                _add_pr_commit(sample_repo, idx, f"src/extra_{idx}.py", 320)
            pre4 = subprocess.run(
                [sys.executable, str(EFF_BIN), "--precheck", "--offline"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(pre4.returncode, 1)


if __name__ == "__main__":
    unittest.main()
