"""Offline upgrade from the first unified Git package, including archives without .git."""

import hashlib
import io
import json
import os
import subprocess
import sys
import zipfile

import test_install as fixture
import test_revision_transfer as transfer

SOURCE = "9078a0a4cc82663d3e30d630cc576a33589ede6968acb3f28b2033e2b9586272"
NATIVE = ".agents/skills"
PRIVATE = ".aidev/skills"


class UnifiedTransfer(transfer.TransferFixture):
    git_source = True

    def seed(self, provider, private=False):
        root = PRIVATE if private else NATIVE
        dist = fixture.DIST
        manifest = json.loads((dist / "upgrade-git.json").read_bytes())
        # A full clone tests the actual published bytes, without running old code.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_ALLOW_PROTOCOL="file"
        )
        history = subprocess.run(
            ["git", "archive", "--format=zip", SOURCE, "kit", "providers"],
            check=False,
            cwd=dist,
            capture_output=True,
            env=env,
            timeout=30,
        )
        if not history.returncode:
            with zipfile.ZipFile(io.BytesIO(history.stdout)) as archive:
                files = {
                    n.removeprefix("kit/"): archive.read(n)
                    for n in archive.namelist()
                    if n.startswith("kit/") and not n.endswith("/")
                }
                files[".github/workflows/aidev.yml"] = archive.read(
                    "providers/github.yml"
                )
                files[".gitlab-ci.yml"] = files[".gitlab/ci/aidev.yml"] = archive.read(
                    "providers/gitlab.yml"
                )
        else:
            # Without Git history use inert component bytes in a separate distribution.
            release = manifest["single_skill"]
            self.assertEqual(release["source_commit"], SOURCE)
            files = {}
            for path in release["files"]:
                data = ("fixture " + path.split("/")[-1] + "\n").encode()
                if path in (
                    "AGENTS.md",
                    "CLAUDE.md",
                    "GEMINI.md",
                    ".github/copilot-instructions.md",
                ):
                    data = b"<!-- aidev:managed:begin -->\ntest\n<!-- aidev:managed:end -->\n"
                if path.endswith("/policy/maintenance.json"):
                    data = (dist / "kit" / path).read_bytes()
                if path == ".aidev/.gitignore":
                    data = b"/local/\n"
                if path == ".aidev/.gitattributes":
                    data = b"*.md text eol=lf\n"
                files[path] = data
            self.q.dist = self.q.directory / "fixture-new"
            self.copy_dist(self.q.dist)
            release["private"] = {}
            release["files"] = {
                k: hashlib.sha256(v).hexdigest() for k, v in files.items()
            }
            fixture.write(self.q.dist / "upgrade-git.json", manifest)
        for name, data in files.items():
            if name.endswith(".yml") and name != {
                "github": ".github/workflows/aidev.yml",
                "gitlab": ".gitlab/ci/aidev.yml",
            }.get(provider):
                continue
            if private:
                name = name.replace(NATIVE + "/", PRIVATE + "/", 1)
                if name.endswith((".md", ".json")) or name in (
                    ".aidev/flow.py",
                    ".aidev/forge.py",
                ):
                    data = data.replace(NATIVE.encode(), PRIVATE.encode())
            if name == "AGENTS.md" and (self.root / name).exists():
                data = self.prefix + b"\r\n" + data.replace(b"\n", b"\r\n")
            fixture.write(self.root / name, data)
            templates = root + "/aidev-sop/assets/templates/"
            if name.startswith(templates):
                fixture.write(self.root / ".aidev" / name.removeprefix(templates), data)
        cfg = json.loads(
            (
                dist / "kit" / NATIVE / "aidev-sop/assets/templates/project.json"
            ).read_bytes()
        )
        cfg.update(
            project_id="existing-project",
            provider=provider,
            target="stable",
            skills=root,
        )
        fixture.write(self.root / transfer.PROJECT, cfg)

    def test_V40_unified_native(self):
        self.roundtrip(False)

    def test_V40_unified_private(self):
        self.roundtrip(True)

    def test_V40_update_only_unedited_standards(self):
        self.install()
        name = ".aidev/standards/development.md"
        fixture.write(self.root / name, "团队开发要求，跟踪数据用途。\n")
        self.commit()
        preview = self.q.migrate("--ci")
        self.assertIn(SOURCE, preview)
        self.assertIn("保留定制规范", preview)
        self.assertIn(name, preview)
        self.assertFalse(self.journal.exists())
        self.q.migrate("--apply", "--ci")
        self.assertFalse(self.q.git("diff", "HEAD", "--", name))
        for standard in ("testing.md", "acceptance.md"):
            actual = self.root / ".aidev/standards" / standard
            template = (
                self.root / NATIVE / "aidev-sop/assets/templates/standards" / standard
            )
            self.assertEqual(actual.read_bytes(), template.read_bytes())
        self.q.migrate("--rollback")
        self.assertFalse(self.q.git("status", "--porcelain"))

    def test_V40_customized_or_missing_unified_component_preserves_baseline(self):
        self.install()
        for name, content in [
            ("scripts/engine.py", b"# local rules\n"),
            ("assets/templates/standards/development.md", None),
        ]:
            path = self.root / NATIVE / "aidev-sop" / name
            before = path.read_bytes()
            if content is None:
                path.unlink()
            else:
                fixture.write(path, content)
            self.commit()
            self.assertIn(name, self.q.migrate("--apply", "--ci", fail=True))
            self.assertFalse(self.journal.exists())
            self.assertTrue((self.root / transfer.BASE).exists())
            self.assertFalse(self.q.git("status", "--porcelain"))
            fixture.write(path, before)

    def test_V40_missing_active_material_keeps_prior_project(self):
        self.install()
        for name in (
            ".aidev/standards/testing.md",
            ".aidev/architecture/current.md",
            ".aidev/product.md",
            ".aidev/policy/maintenance.json",
        ):
            path = self.root / name
            before = path.read_bytes()
            path.unlink()
            self.commit()
            self.assertIn(name, self.q.migrate("--apply", "--ci", fail=True))
            self.assertFalse(self.journal.exists())
            self.assertTrue((self.root / transfer.BASE).exists())
            self.assertFalse(self.q.git("status", "--porcelain"))
            fixture.write(path, before)

    def test_V40_distribution_omission_cannot_retire_trusted_file(self):
        self.install()
        q = self.q
        if q.dist == fixture.DIST:
            q.dist = q.directory / "fixture-new"
            self.copy_dist(q.dist)
            name = "upgrade-git.json"
            fixture.write(q.dist / name, (fixture.DIST / name).read_bytes())
        (q.dist / "kit/.aidev/FILES.md").unlink()
        q.migrate("--apply", "--ci", fail=True)
        self.assertFalse(self.journal.exists())
        self.assertTrue((self.root / ".aidev/FILES.md").exists())
        self.assertFalse(q.git("status", "--porcelain"))

    def test_V40_ignored_untracked_standard_never_replaced(self):
        self.install()
        name = ".aidev/standards/testing.md"
        self.q.git("rm", "--cached", name)
        fixture.write(self.root / ".gitignore", "/" + name + "\n")
        self.commit()
        self.assertIn(name, self.q.migrate("--apply", "--ci", fail=True))
        self.assertFalse(self.journal.exists())
        self.assertTrue((self.root / transfer.BASE).exists())
        self.assertFalse(self.q.git("status", "--porcelain"))

    def test_V40_team_rules_block_unreviewed_baseline_then_merge(self):
        self.seed("git")
        q = self.q
        cfg = fixture.read_config(self.root)
        cfg.update(
            ready=True,
            modules={"access": ["access.py", "tests/*"]},
            checks={
                "owner": {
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
        fixture.write(self.root / transfer.PROJECT, cfg)
        fixture.write(self.root / transfer.BASE, {"old": "retired"})
        for name in ("product", "architecture/modules", "architecture/current"):
            fixture.write(self.root / ".aidev" / (name + ".md"), "只有记录所有者可读。")
        fixture.write(self.root / "access.py", "def allowed(a, b): return a == b\n")
        fixture.write(
            self.root / "tests/test_access.py",
            "import unittest, access\nclass Access(unittest.TestCase):\n"
            "    def test_deny(self): self.assertFalse(access.allowed('a','b'))\n",
        )
        team = self.root / ".aidev/standards/testing.md"
        addition = "\n## 团队补充\n\n每个数据入口都要验证不同所有者之间的拒绝场景。\n"
        fixture.write(team, addition)
        self.commit()
        q.migrate("--apply")
        self.commit()
        cmd = (sys.executable, "-I", "-B", ".aidev/flow.py", "baseline")
        self.assertIn("testing.md", q.call(*cmd, cwd=self.root, fail=True))
        self.assertFalse(fixture.read_config(self.root)["ready"])
        template = (
            self.root / NATIVE / "aidev-sop/assets/templates/standards/testing.md"
        )
        fixture.write(team, template.read_bytes() + addition.encode())
        self.commit()
        self.assertTrue(json.loads(q.call(*cmd, cwd=self.root))["ready"])
        self.assertIn(addition, team.read_text(encoding="utf-8"))
        self.assertIn(
            "owner", json.loads((self.root / transfer.BASE).read_bytes())["checks"]
        )
