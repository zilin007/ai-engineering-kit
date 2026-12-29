"""Local V6 release migration exercises. Use the exact original ZIP when available."""

import hashlib
import os
import subprocess
import json
import shutil
import sys
import unittest
import zipfile

import test_install as fixture

DIST = fixture.DIST
ORIGINAL = DIST.parent / "ai-engineering-kit-v6.0.0.zip"
ORIGINAL_SHA = "a3538b2b818f8760133bef0b2e206b76b8e14f1dab7e06e28a1ddec6da97783d"
PROJECT = ".aidev/project.json"
BASE = ".aidev/baseline.json"


class RevisionTransfer(unittest.TestCase):
    def setUp(self):
        self.q = q = fixture.TestInstall()
        self.addCleanup(q.doCleanups)
        q.setUp()
        q.init()
        self.root = q.repo
        self.journal = self.root / ".git/aidev-v6-rollback.json"
        if ORIGINAL.is_file():
            self.assertEqual(
                hashlib.sha256(ORIGINAL.read_bytes()).hexdigest(), ORIGINAL_SHA
            )
            with zipfile.ZipFile(ORIGINAL) as release:
                release.extractall(q.directory)
            self.old = q.directory / "ai-engineering-kit-v6"
        else:
            # Standalone release tests use an inert old-kit fixture and its own manifest.
            self.old = q.directory / "fixture-old"
            self.copy_dist(self.old)
            self.q.dist = q.directory / "fixture-new"
            self.copy_dist(self.q.dist)
            old = self.old / "kit"
            fixture.write(
                old / PROJECT,
                dict(json.loads((old / PROJECT).read_bytes()), release="6.0.0"),
            )
            fixture.write(old / ".aidev/common.py", "# previous release\n")
            for name in (
                "AGENTS.md",
                "GEMINI.md",
                "CLAUDE.md",
                ".github/copilot-instructions.md",
            ):
                fixture.write(
                    old / name,
                    "<!-- aidev:v6:begin -->\nfixture\n<!-- aidev:v6:end -->\n",
                )
            manifest = json.loads((DIST / "upgrade-v6.json").read_bytes())
            for path in old.rglob("*"):
                if path.is_file():
                    name = path.relative_to(old).as_posix()
                    raw = path.read_bytes()
                    for key, value in (
                        (name, raw),
                        (
                            name.replace(".agents/skills/", ".aidev/skills/"),
                            raw.replace(b".agents/skills", b".aidev/skills"),
                        ),
                    ):
                        manifest.setdefault(key, []).append(
                            hashlib.sha256(value).hexdigest()
                        )
            fixture.write(self.q.dist / "upgrade-v6.json", manifest)

    @staticmethod
    def copy_dist(target):
        for folder in ("kit", "providers"):
            shutil.copytree(DIST / folder, target / folder)
        for name in ("install.py", "upgrade.py"):
            shutil.copy2(DIST / name, target / name)

    def commit(self):
        self.q.git("add", "-A")
        self.q.git("commit", "-qm", "fixture")

    def install(self, private=False):
        q = self.q
        self.prefix = "保留团队约定\r\n".encode()
        fixture.write(self.root / "AGENTS.md", self.prefix)
        if private:
            fixture.write(
                self.root / ".gitlab-ci.yml", "project-only:\n  script: echo private\n"
            )
        q.call(
            sys.executable,
            "-B",
            self.old / "install.py",
            self.root,
            "--provider",
            "gitlab" if private else "github",
            "--ci",
            *(["--private-skills"] if private else []),
        )
        self.cfg = dict(
            fixture.read_config(self.root),
            ready=True,
            custom={"approved": ["a", "b"]},
            max_repairs=9,
        )
        fixture.write(self.root / PROJECT, self.cfg)
        fixture.write(self.root / BASE, {"old": "confirmed"})
        fixture.write(self.root / ".aidev/product.md", "团队业务资料\n")
        fixture.write(self.root / ".aidev/policy/maintenance.json", {"custom": True})
        fixture.write(self.root / ".aidev/local/unshared.txt", "不可覆盖")
        fixture.write(self.root / ".aidev/changes/old/plan.json", {"key": "previous"})
        self.commit()

    def ledger(self, **edits):
        state = {
            "schema": 6,
            "project_id": self.cfg["project_id"],
            "target": "stable",
            "rev": 1,
            "work": {},
            "reports": {},
            "issues": {},
            "effects": {"operation": {"state": "unknown"}},
        }
        state.update(edits)
        q = self.q
        tmp = self.root / "test-ledger"
        fixture.write(tmp, state)
        oid = q.git("hash-object", "-w", tmp.name).strip()
        tmp.unlink()
        tree = q.call("git", "-C", self.root, "rev-parse", "HEAD^{tree}").strip()
        q.git("switch", "-qc", "aidev-meta")
        try:
            q.git("update-index", "--add", "--cacheinfo", f"100644,{oid},state.json")
            q.git("commit", "-qm", "offline ledger")
            self.assertNotEqual(q.git("rev-parse", "HEAD^{tree}").strip(), tree)
        finally:
            q.git("switch", "-q", "stable")
        return q.git("rev-parse", "aidev-meta")

    def roundtrip(self, private):
        self.install(private)
        q = self.q
        rev = self.ledger()
        old = (self.root / "AGENTS.md").read_bytes()
        self.assertIn("ready=false", q.migrate("--ci"))
        self.assertFalse(self.journal.exists())
        self.assertFalse(q.git("status", "--porcelain"))
        q.migrate("--apply", "--ci")
        self.assertEqual(
            fixture.read_config(self.root),
            dict(
                {k: v for k, v in self.cfg.items() if k != "release"},
                source="git",
                ready=False,
            ),
        )
        self.assertFalse((self.root / BASE).exists())
        self.assertTrue(self.journal.is_file())
        self.assertEqual(q.git("rev-parse", "aidev-meta"), rev)
        self.assertFalse(
            q.git(
                "diff",
                "HEAD",
                "--",
                ".aidev/product.md",
                ".aidev/changes",
                ".aidev/policy",
                ".gitlab-ci.yml" if private else ".none",
            )
        )
        self.assertEqual(
            (self.root / ".aidev/local/unshared.txt").read_text(encoding="utf-8"),
            "不可覆盖",
        )
        new = (self.root / "AGENTS.md").read_bytes()
        self.assertTrue(new.startswith(self.prefix))
        self.assertIn(b"cycle --actor", new)
        self.assertEqual(new.count(b"<!-- aidev:managed:begin -->"), 1)
        status = json.loads(
            q.call(
                sys.executable, "-I", "-B", ".aidev/flow.py", "status", cwd=self.root
            )
        )
        self.assertEqual(status["phase"], "bootstrap")
        q.migrate("--rollback", "--dry-run")
        self.assertTrue(self.journal.is_file())
        fixture.write(self.root / "notes.txt", "user")
        q.migrate("--rollback")
        self.assertFalse(self.journal.exists())
        self.assertEqual(q.git("status", "--porcelain").strip(), "?? notes.txt")
        self.assertEqual(q.git("rev-parse", "aidev-meta"), rev)
        self.assertEqual((self.root / "AGENTS.md").read_bytes(), old)
        self.assertEqual(fixture.read_config(self.root), self.cfg)

    def test_V30_native_roundtrip(self):
        self.roundtrip(False)

    def test_V30_private_gitlab_roundtrip(self):
        self.roundtrip(True)

    def test_V30_customized_trusted_components_no_partial_upgrade(self):
        self.install()
        q = self.q
        fixture.write(self.root / ".aidev/engine.py", "# team custom")
        self.commit()
        self.assertIn("engine.py", q.migrate("--apply", "--ci", fail=True))
        team = self.root / "AGENTS.md"
        fixture.write(
            team,
            team.read_bytes().replace(
                b"<!-- aidev:v6:end -->", b"custom\n<!-- aidev:v6:end -->"
            ),
        )
        self.commit()
        self.assertIn("AGENTS.md", q.migrate("--apply", "--ci", fail=True))
        self.assertFalse(self.journal.exists())
        self.assertFalse(q.git("status", "--porcelain"))

    def test_V30_outstanding_work_and_foreign_ledger_block_application(self):
        self.install()
        rev = self.ledger(
            work={"pending": {"key": "previous", "pause": {"kind": "user"}}}
        )
        self.assertIn("pending", self.q.migrate("--ci"))
        self.assertIn("在途", self.q.migrate("--ci", "--apply", fail=True))
        self.assertEqual(self.q.git("rev-parse", "aidev-meta"), rev)
        self.assertFalse(self.journal.exists())
        self.assertFalse(self.q.git("status", "--porcelain"))
        fixture.write(self.root / PROJECT, dict(self.cfg, project_id="another"))
        self.commit()
        self.assertIn("另一项目", self.q.migrate("--ci", "--apply", fail=True))

    def test_V30_rollback_does_not_discard_new_ledger_facts(self):
        self.install()
        q = self.q
        self.ledger()
        q.migrate("--ci", "--apply")
        q.git("update-ref", "refs/heads/aidev-meta", "HEAD")
        self.assertIn("协调记录已变化", q.migrate("--rollback", fail=True))
        self.assertTrue(self.journal.exists())
        self.assertEqual(fixture.read_config(self.root)["source"], "git")
        self.assertNotIn("release", fixture.read_config(self.root))

    def test_V30_interrupted_application_reversible(self):
        self.install()
        prog = """import sys, os
sys.path.insert(0,sys.argv[1])
import install,upgrade
orig = install.write_one
def stop(root,name,before,after):
    orig(root,name,before,after)
    os._exit(75)
install.write_one=stop
from argparse import Namespace
upgrade.upgrade(Namespace(directory=install.Path(sys.argv[2]),apply=True,rollback=False,dry_run=False,ci=True,private_skills=False,provider=None,target=None))
"""
        # -I ignores PYTHONUTF8. Enable it explicitly to avoid a console
        # encoding error before the first write on non-UTF-8 Windows hosts.
        interrupted = subprocess.run(
            [
                sys.executable,
                "-I",
                "-X",
                "utf8",
                "-B",
                "-c",
                prog,
                self.q.dist,
                self.root,
            ],
            cwd=self.q.directory,
            env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(
            interrupted.returncode, 75, interrupted.stdout + interrupted.stderr
        )
        self.assertTrue(self.journal.exists())
        self.assertTrue(self.q.git("status", "--porcelain"))
        self.q.migrate("--rollback")
        self.assertFalse(self.q.git("status", "--porcelain"))
        self.assertEqual(fixture.read_config(self.root), self.cfg)

    def test_V30_plain_git_upgrade_requires_real_new_baseline(self):
        q = self.q
        q.call(sys.executable, "-B", self.old / "install.py", self.root)
        cfg = fixture.read_config(self.root)
        cfg.update(
            ready=True,
            modules={"demo": ["demo.py", "tests/*"]},
            checks={
                "business": {
                    "kind": "acceptance",
                    "argv": [
                        "@python",
                        ".aidev/tools/unittest_report.py",
                        "-s",
                        "tests",
                    ],
                }
            },
        )
        fixture.write(self.root / PROJECT, cfg)
        fixture.write(self.root / BASE, {"old": "passing"})
        for name in (
            "product.md",
            "architecture/modules.md",
            "architecture/current.md",
        ):
            fixture.write(self.root / ".aidev" / name, "只允许本人读取。")
        fixture.write(
            self.root / "demo.py", "def allowed(owner, viewer): return True\n"
        )
        fixture.write(
            self.root / "tests/test_owner.py",
            "import unittest\nimport demo\nclass Auth(unittest.TestCase):\n    def test_deny(self): self.assertFalse(demo.allowed('a','b'))\n",
        )
        self.commit()
        q.migrate("--apply")
        cmd = (sys.executable, "-I", "-B", ".aidev/flow.py", "baseline")
        q.call(*cmd, cwd=self.root, fail=True)
        self.assertFalse(fixture.read_config(self.root)["ready"])
        self.assertFalse((self.root / BASE).exists())
        fixture.write(
            self.root / "demo.py",
            "def allowed(owner, viewer): return owner == viewer\n",
        )
        self.commit()
        result = json.loads(q.call(*cmd, cwd=self.root))
        self.assertTrue(result["ready"])
        observed = json.loads((self.root / BASE).read_bytes())
        self.assertIn("business", observed["checks"])
        self.assertEqual(observed["base"], q.git("rev-parse", "HEAD").strip())
        self.assertEqual(
            fixture.read_config(self.root)["project_id"], cfg["project_id"]
        )
        self.assertTrue(fixture.read_config(self.root)["ready"])
        self.assertIn("产生新提交", q.migrate("--rollback", fail=True))
