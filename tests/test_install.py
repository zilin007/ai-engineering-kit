"""End-to-end installation checks in temporary repositories only."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

DIST = Path(__file__).resolve().parents[1]


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, dict):
        content = json.dumps(content, ensure_ascii=False)
    path.write_bytes(content.encode() if isinstance(content, str) else content)


def read_config(root):
    return json.loads((root / ".aidev/project.json").read_bytes())


class TestInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.repo = self.directory / "示例 项目"
        self.dist = DIST

    def call(self, *args, fail=False, cwd=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["PYTHONUTF8"] = "1"
        p = subprocess.run(
            [str(a) for a in args],
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=cwd or self.directory,
        )
        self.assertEqual(p.returncode != 0, fail, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def git(self, *args):
        return self.call(
            "git",
            "-c",
            "user.name=Kit",
            "-c",
            "user.email=kit@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            *args,
            cwd=self.repo,
        )

    def init(self):
        self.repo.mkdir()
        self.git("init", "-q", "-b", "stable")
        self.git("config", "core.autocrlf", "false")

    def installer(self, *args, fail=False):
        return self.call(
            sys.executable, self.dist / "install.py", self.repo, *args, fail=fail
        )

    def migrate(self, *args, fail=False):
        return self.call(
            sys.executable, self.dist / "upgrade.py", self.repo, *args, fail=fail
        )

    def test_V09_new_project_no_write_preview_idempotence_and_modes(self):
        self.installer("--dry-run")
        self.assertFalse(self.repo.exists())
        self.installer("--target", "开发", "--provider", "github", "--ci")
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD").strip(), "开发")
        config = read_config(self.repo)
        self.assertTrue(config["project_id"])
        self.assertEqual(
            (config["target"], config["provider"], config["ready"]),
            ("开发", "github", False),
        )
        self.assertEqual(len(list((self.repo / ".agents").rglob("SKILL.md"))), 1)
        self.assertFalse((self.repo / ".aidev/workflows").exists())
        self.assertTrue((self.repo / ".github/workflows/aidev.yml").is_file())
        self.assertFalse((self.repo / ".gitlab-ci.yml").exists())
        if os.name != "nt":
            self.assertTrue(os.access(self.repo / ".aidev/flow.sh", os.X_OK))
        self.assertFalse(self.git("ls-files").strip())
        write(self.repo / ".aidev/product.md", "实际业务")
        self.installer("--ci")
        self.assertEqual(read_config(self.repo), config)
        self.assertEqual(
            (self.repo / ".aidev/product.md").read_bytes(), "实际业务".encode()
        )
        self.installer("--private-skills", fail=True)

    def test_existing_project_preserves_instructions_and_gitlab(self):
        self.init()
        existing = "原始项目约定\r\n".encode()
        write(self.repo / "AGENTS.md", existing)
        write(self.repo / "CLAUDE.md", existing)
        write(self.repo / ".gitlab-ci.yml", "existing:\n  script: true\n")
        write(self.repo / ".agents/skills/other/SKILL.md", "original")
        self.installer("--provider", "gitlab", "--ci", "--private-skills")
        self.installer("--ci")
        cfg = read_config(self.repo)
        self.assertEqual(cfg["target"], "stable")
        self.assertEqual(cfg["skills"], ".aidev/skills")
        for entry in ("AGENTS.md", "CLAUDE.md"):
            data = (self.repo / entry).read_bytes()
            self.assertTrue(data.startswith(existing))
            self.assertIn(b".aidev/skills/aidev-sop/SKILL.md", data)
            self.assertEqual(data.count(b"aidev:managed:begin"), 1)
        self.assertEqual(len(list((self.repo / ".agents").rglob("SKILL.md"))), 1)
        self.assertEqual(len(list((self.repo / ".aidev/skills").rglob("SKILL.md"))), 1)
        self.assertEqual(
            (self.repo / ".gitlab-ci.yml").read_bytes(), b"existing:\n  script: true\n"
        )
        self.assertTrue((self.repo / ".gitlab/ci/aidev.yml").is_file())

    def test_V09_conflict_falls_back_to_private_root(self):
        self.init()
        write(self.repo / ".agents/skills/aidev-sop/SKILL.md", "custom")
        write(self.repo / "AGENTS.md", "manual")
        self.installer()
        self.assertEqual(read_config(self.repo)["skills"], ".aidev/skills")
        self.assertTrue((self.repo / "AGENTS.md").read_bytes().startswith(b"manual"))
        self.installer("--private-skills")
        self.assertEqual(
            (self.repo / ".agents/skills/aidev-sop/SKILL.md").read_bytes(), b"custom"
        )

    def test_V09_forbidden_target_or_platform(self):
        self.installer("--target", "a/../b", fail=True)
        self.installer("--target", "AIDEV-META", fail=True)
        self.installer("--ci", fail=True)
        self.assertFalse(self.repo.exists())
        self.repo.mkdir()
        write(self.repo / "existing.txt", "existing")
        self.installer(fail=True)
        self.assertFalse((self.repo / ".git").exists())

    def test_V09_incomplete_distribution_never_installs(self):
        self.dist = self.directory / "partial"
        shutil.copytree(DIST / "kit", self.dist / "kit")
        shutil.copy2(DIST / "install.py", self.dist / "install.py")
        (self.dist / "kit/.agents/skills/aidev-sop/scripts/dispatcher.py").unlink()
        self.assertIn("dispatcher.py", self.installer(fail=True))
        self.assertFalse(self.repo.exists())

    def test_V09_duplicate_identity_refused_and_entry_has_read_only_routing(self):
        self.installer()
        self.assertIn(
            "cycle --actor", (self.repo / "AGENTS.md").read_text(encoding="utf-8")
        )
        self.assertIn("consult", (self.repo / "AGENTS.md").read_text(encoding="utf-8"))
        cfg = self.repo / ".aidev/project.json"
        invalid = cfg.read_bytes().replace(b"{", b'{"project_id":"other",', 1)
        cfg.write_bytes(invalid)
        self.assertIn("重复字段", self.installer(fail=True))
        self.assertEqual(cfg.read_bytes(), invalid)

    def test_V28_case_collision_before_writes(self):
        self.init()
        write(self.repo / "agents.md", "project")
        self.installer(fail=True)
        self.assertFalse((self.repo / ".aidev").exists())

    def test_ci_collision_is_atomic(self):
        self.init()
        write(self.repo / ".github/workflows/aidev.yml", "custom CI")
        self.installer("--provider", "github", "--ci", fail=True)
        self.assertFalse((self.repo / ".aidev").exists())
        self.assertEqual(
            (self.repo / ".github/workflows/aidev.yml").read_bytes(), b"custom CI"
        )

    def test_no_symlink_escape(self):
        self.init()
        outside = self.directory / "elsewhere"
        outside.mkdir()
        try:
            (self.repo / ".aidev").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("当前用户不能创建符号链接")
        self.installer(fail=True)
        self.assertFalse(list(outside.iterdir()))

    def test_V28_wrappers(self):
        modes = []
        if shutil.which("sh") and os.name != "nt":
            modes.append((["sh"], "sh"))
        pwsh = shutil.which("pwsh") or shutil.which("powershell")
        if pwsh:
            modes.append(([pwsh, "-NoProfile", "-File"], "ps1"))
        if not modes:
            self.skipTest("环境未提供 sh 或 PowerShell")
        for runner, ext in modes:
            target = self.directory / f"{ext} 项目"
            self.call(*runner, DIST / f"install.{ext}", target, "--target", "develop")
            self.assertEqual(read_config(target)["target"], "develop")
            self.call(*runner, DIST / f"upgrade.{ext}", target, fail=True)
            command = target / ".aidev" / ("flow." + ext)
            result = self.call(*runner, command, "status", cwd=target)
            self.assertEqual(json.loads(result)["phase"], "unborn")
            self.call(*runner, command, "no-such-action", cwd=target, fail=True)

    def test_V28_powershell_pipeline_and_redirected_utf8(self):
        pwsh = shutil.which("pwsh") or shutil.which("powershell")
        if not pwsh:
            self.skipTest("环境未提供 PowerShell")
        self.installer()
        runner = [pwsh, "-NoProfile", "-NonInteractive"]
        flow = ["./.aidev/flow.ps1", "cycle", "--input", "-"]
        command = (
            "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
            "$env:KIT_TEST_JSON -split [Environment]::NewLine | & "
            + " ".join(flow)
            + "; exit $LASTEXITCODE"
        )
        for pipeline in (True, False):
            for raw, expected in (
                ('{\r\n  "intent": "consult"\r\n}', 0),
                ('{"测试": 1, "测试": 2}', 1),
            ):
                with self.subTest(pipeline=pipeline, expected=expected):
                    proc = subprocess.run(
                        runner
                        + (["-Command", command] if pipeline else ["-File", *flow]),
                        cwd=self.repo,
                        env=dict(os.environ, KIT_TEST_JSON=raw),
                        input=b"" if pipeline else raw.encode("utf-8"),
                        capture_output=True,
                        timeout=30,
                    )
                    self.assertEqual(
                        proc.returncode, expected, (proc.stdout, proc.stderr)
                    )
                    data = json.loads(proc.stdout)
                    if expected:
                        self.assertIn("重复字段 测试", data["error"])
                    else:
                        self.assertEqual(data["action"], "answer")
                        self.assertEqual(data["intent"], "consult")

    def test_V28_real_lock_abort_and_recovery(self):
        self.installer()
        worker = "import sys;sys.path.insert(0,'.agents/skills/aidev-sop/scripts');import common\nwith common.mutex():\n print('locked',flush=True); sys.stdin.readline()"
        with subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", worker],
            cwd=self.repo,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as running:
            try:
                self.assertEqual(running.stdout.readline().strip(), "locked")
                self.installer("--dry-run")
                sh = self.repo / ".aidev/flow.sh"
                sh.unlink()
                self.installer(fail=True)
                self.assertFalse(sh.exists())
                self.call(
                    sys.executable,
                    "-B",
                    ".aidev/flow.py",
                    "refresh",
                    cwd=self.repo,
                    fail=True,
                )
            finally:
                running.kill()
                running.communicate(timeout=8)
        self.assertTrue(
            json.loads(
                self.call(
                    sys.executable, "-B", ".aidev/flow.py", "refresh", cwd=self.repo
                )
            )["ok"]
        )
        self.assertNotIn(
            "refs/heads/aidev-meta", self.git("for-each-ref", "--format=%(refname)")
        )

    def legacy(self):
        # These are deliberately inert fixtures, paired with a test-only manifest.
        self.init()
        self.dist = self.directory / "发行包"
        shutil.copytree(DIST / "kit", self.dist / "kit")
        for name in ("install.py", "upgrade.py"):
            shutil.copy2(DIST / name, self.dist / name)
        old = {
            ".aidev/project.json": '{"schema":5,"release":"5.0.0","project_id":"old-project-id","skills":".agents/skills","target":"stable","review":"independent","modules":{"orders":["orders/*"]},"checks":{"bad":"old-command"}}',
            ".aidev/runtime5.py": "historical v5 library",
            ".aidev/flow.py": "old flow",
            ".aidev/guard.py": "old guard",
            ".aidev/architecture/current.md": "architecture",
            "AGENTS.md": "<!-- aidev:v5:begin -->\nold entry\n<!-- aidev:v5:end -->\n",
        }
        for path in json.loads((DIST / "upgrade-v5.json").read_text(encoding="utf-8")):
            if path.startswith(".agents/skills/"):
                old[path] = "test-only V5 path " + path
        fingerprints = {}
        for name, data in old.items():
            write(self.repo / name, data)
            fingerprints[name] = [hashlib.sha256(data.encode()).hexdigest()]
        write(self.dist / "upgrade-v5.json", fingerprints)
        write(
            self.repo / "AGENTS.md",
            "外层约定\r\n" + old["AGENTS.md"].replace("\n", "\r\n"),
        )
        write(self.repo / ".aidev/architecture/current.md", "现行业务架构")
        write(self.repo / ".aidev/baseline.json", {"checks": "old-green"})
        self.closed = "20260618-已交付"
        self.open = "20260622-未交付"
        for k in (self.open, self.closed):
            write(
                self.repo / f".aidev/changes/{k}/plan.json",
                {"approval": {"actor": "old"}, "version": "old"},
            )
            write(
                self.repo / f".aidev/changes/{k}/request.json", {"implementer": "old"}
            )
        write(
            self.repo / f".aidev/changes/{self.closed}/closed.json", {"approval": True}
        )
        write(
            self.repo / f".aidev/changes/{self.closed}/acceptance.json",
            {"criteria": [{"passed": True}]},
        )
        for k in ["a", "b", "c"]:
            write(
                self.repo
                / f".aidev/reports/delivery/{self.closed}/receipts/v1/{k}.json",
                {"event": "resolved" if k == "c" else "follow-up"},
            )
        write(
            self.repo / ".aidev/maintenance/runs/old.json",
            {"success": True, "end": "old-commit"},
        )
        write(self.repo / ".aidev/knowledge/cards/旧规则.md", "旧知识")
        self.git("add", "-A")
        self.git("commit", "-qm", "v5")
        self.inventory = self.repo / ".aidev/migration-v5.json"

    def test_V30_shadow_preflight_reversal_and_preservation(self):
        self.legacy()
        out = self.migrate()
        self.assertIn(self.open, out)
        self.assertIn("unverified-history", out)
        self.assertFalse(self.git("status", "--porcelain").strip())
        self.migrate("--apply")
        self.assertFalse((self.repo / ".aidev/baseline.json").exists())
        self.assertEqual(
            (self.repo / ".aidev/architecture/current.md").read_text(encoding="utf-8"),
            "现行业务架构",
        )
        inv = json.loads(self.inventory.read_bytes())
        self.assertEqual(set(inv["legacy"]), {self.open, self.closed})
        self.assertEqual(inv["entries"][self.closed]["status"], "unverified-history")
        self.assertEqual(inv["active"], [self.open])
        self.assertEqual(len(inv["unresolved"]), 2)
        self.assertEqual(len(inv["knowledge_review"]), 1)
        self.assertEqual(len(inv["cursor_review"]), 1)
        self.assertTrue(
            inv["entries"][self.open]["approval_reference"].endswith(
                "plan.json#approval"
            )
        )
        self.assertFalse(
            self.git(
                "diff",
                "HEAD",
                "--",
                ".aidev/changes",
                ".aidev/knowledge",
                ".aidev/maintenance",
                ".aidev/reports",
            )
        )
        self.assertEqual(len(list((self.repo / ".agents").rglob("SKILL.md"))), 1)
        self.assertIn(b"aidev:managed:begin", (self.repo / "AGENTS.md").read_bytes())
        cfg = read_config(self.repo)
        self.assertFalse(cfg["ready"])
        self.assertEqual(cfg["project_id"], "old-project-id")
        self.assertEqual(cfg["review"], "independent")
        self.assertNotIn("bad", cfg["checks"])
        write(self.repo / "outside.txt", "unrelated data")
        self.migrate("--rollback", "--dry-run")
        self.assertTrue(self.inventory.is_file())
        self.migrate("--rollback")
        self.assertEqual(self.git("status", "--porcelain").strip(), "?? outside.txt")

    def test_V30_migration_tracks_other_branches(self):
        self.legacy()
        self.git("switch", "-qc", "pending")
        write(self.repo / ".aidev/changes/20261010-分支任务/request.json", {})
        self.git("add", "-A")
        self.git("commit", "-qm", "pending")
        self.git("switch", "-q", "stable")
        self.migrate("--apply")
        inv = json.loads(self.inventory.read_bytes())
        self.assertIn(
            "20261010-分支任务", inv["branches"]["refs/heads/pending"]["open"]
        )
        self.assertEqual(self.git("branch", "--show-current").strip(), "stable")
        self.git("branch", "aidev-meta")
        self.migrate("--rollback", fail=True)
        self.assertTrue(self.inventory.exists())
        self.assertTrue(self.git("show-ref", "--verify", "refs/heads/aidev-meta"))

    def test_V30_refuse_dirty_or_customized(self):
        self.legacy()
        write(self.repo / "outside.txt", "user")
        self.migrate("--apply", fail=True)
        write(self.repo / ".agents/skills/aidev-sop/SKILL.md", "custom")
        self.git("add", "-A")
        self.git("commit", "-qm", "changed skill")
        self.assertIn("aidev-sop", self.migrate("--apply", fail=True))
        self.assertFalse(self.git("status", "--porcelain").strip())

    def test_V30_rollback_no_clobber(self):
        self.legacy()
        self.migrate("--apply")
        write(self.repo / "AGENTS.md", "edited")
        self.migrate("--rollback", fail=True)
        self.assertEqual((self.repo / "AGENTS.md").read_bytes(), b"edited")
        self.assertTrue(self.inventory.is_file())


if __name__ == "__main__":
    unittest.main()
