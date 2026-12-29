"""Use real installations to verify admission, drift detection and evidence."""

import shutil
import unittest

import test_install as installation
import test_lifecycle as sample


class Admission(unittest.TestCase):
    def setUp(self):
        self.i = installation.TestInstall()
        self.addCleanup(self.i.doCleanups)
        self.i.setUp()

    def test_V43_unregistered_distribution_file_never_reaches_project(self):
        i = self.i
        i.dist = i.directory / "distribution"
        shutil.copytree(installation.DIST / "kit", i.dist / "kit")
        shutil.copy2(installation.DIST / "install.py", i.dist / "install.py")
        for path in (
            "notes.txt",
            ".aidev/changes/draft/plan.json",
            ".aidev/tools/debug.py",
        ):
            extra = i.dist / "kit" / path
            installation.write(extra, "not a release input")
            self.assertIn(path, i.installer(fail=True))
            self.assertFalse(i.repo.exists())
            extra.unlink()

    def test_V43_real_inventory_both_roots_and_conditional_ci(self):
        i = self.i
        for private in (False, True):
            i.repo = i.directory / str(private)
            i.installer(
                "--provider",
                "github",
                "--ci",
                *(["--private-skills"] if private else []),
            )
            files = {
                p.relative_to(i.repo).as_posix()
                for p in i.repo.rglob("*")
                if p.is_file() and ".git" not in p.relative_to(i.repo).parts
            }
            prefix = (".aidev" if private else ".agents") + "/skills/aidev-sop/"
            table = (i.repo / ".aidev/FILES.md").read_text(encoding="utf8")
            static = table.split("<!-- aidev:inventory:begin -->")[1].split(
                "<!-- aidev:inventory:end -->"
            )[0]
            paths = [
                row.split("`")[1]
                for row in static.splitlines()
                if row.startswith("| `")
            ]
            self.assertEqual(len(paths), len(set(paths)))
            self.assertEqual(
                files,
                {prefix + p[2:] if p.startswith("S/") else p for p in paths}
                | {".github/workflows/aidev.yml"},
            )
            self.assertFalse((i.repo / ".aidev/changes").exists())

    def test_V44_enterprise_controls_required_before_initial_checks(self):
        i = self.i
        i.installer()
        i.git("add", "-A")
        i.git("commit", "-qm", "installed")
        for name in ("product", "architecture/current", "architecture/modules"):
            installation.write(
                i.repo / (".aidev/" + name + ".md"), "已明确账单范围和边界"
            )
        doc = i.repo / ".aidev/standards/testing.md"
        original = doc.read_text(encoding="utf8")
        for draft in [
            "# 测试规范\n所有测试通过",
            original + "\n## TST-01 重复\n",
            original.replace("**要求**", "**未定义**", 1),
        ]:
            installation.write(doc, draft)
            error = i.call(
                installation.sys.executable,
                "-B",
                ".aidev/flow.py",
                "baseline",
                cwd=i.repo,
                fail=True,
            )
            self.assertIn("testing.md", error)
            self.assertFalse((i.repo / ".aidev/baseline.json").exists())


class Governance(unittest.TestCase):
    def setUp(self):
        self.q = sample.Lifecycle("test_V11_V12_resume_after_red")
        self.addCleanup(self.q.doCleanups)
        self.q.setUp()

    def test_V45_pin_governance_separately_from_team_instructions(self):
        q = self.q
        old = q.git("rev-parse", "aidev-meta")
        q.git("rm", "--cached", ".aidev/baseline.json")
        self.assertFalse(q.flow("audit")["ready"])
        q.git("restore", "--staged", ".aidev/baseline.json")
        for name in (
            ".aidev/standards/development.md",
            ".aidev/standards/testing.md",
            ".aidev/standards/acceptance.md",
            ".aidev/FILES.md",
            ".aidev/policy/maintenance.json",
            ".aidev/.gitignore",
            ".aidev/.gitattributes",
        ):
            q.write(name, (q.r / name).read_bytes().decode() + "\n")
            self.assertIn(name, q.flow("cycle", fail=True)["error"])
            self.assertFalse(q.flow("audit")["ready"])
            q.git("restore", name)
        for name in (
            "AGENTS.md",
            "GEMINI.md",
            "CLAUDE.md",
            ".github/copilot-instructions.md",
        ):
            raw = (q.r / name).read_bytes().decode()
            q.write(name, "团队已有说明\n" + raw)
            self.assertTrue(q.flow("audit")["ready"])
            q.write(
                name,
                raw.replace(
                    "<!-- aidev:managed:end -->", "改写\n<!-- aidev:managed:end -->"
                ),
            )
            self.assertIn(name, q.flow("cycle", fail=True)["error"])
            q.git("restore", name)
        self.assertEqual(q.git("rev-parse", "aidev-meta"), old)

    def test_V46_refuse_undeclared_and_tracked_local_material_without_deleting(self):
        q = self.q
        for name in (
            ".aidev/random.md",
            ".aidev/local/secret.txt",
            ".aidev/changes/" + q.key + "/extra.json",
            ".aidev/reports/delivery/arbitrary/v1.md",
            ".aidev/knowledge/loose.md",
        ):
            q.write(name, "unreviewed")
            if "/local/" in name:
                self.assertTrue(q.flow("audit")["ready"])
                q.git("add", "-f", name)
            self.assertIn(name, q.flow("cycle", fail=True)["error"])
            self.assertFalse(q.flow("audit")["ready"])
            self.assertEqual((q.r / name).read_bytes(), b"unreviewed")
            if "/local/" in name:
                q.git("restore", "--staged", name)
            (q.r / name).unlink()
        self.assertTrue(q.flow("audit")["ready"])

    def test_V47_scoped_controls_receipts_and_organization_gaps(self):
        q = self.q
        audit = q.flow("audit", body={"files": True})["governance"]
        self.assertEqual(len(audit["controls"]), 18)
        self.assertIn(".aidev/FILES.md", audit["files"])
        self.assertIn("self_review", audit["external_gaps"])
        q.approve()
        packet = q.flow("cycle")
        self.assertEqual(packet["action"], "red")
        self.assertIn("TST-03", packet["standards"][".aidev/standards/testing.md"])
        q.write("tests/test_inbox.py", sample.BEFORE + sample.EXTRA)
        q.flow("red", q.key)
        q.work()
        q.flow("review", q.key, sample.REVIEW)
        q.flow("accept", q.key, {"items": [sample.AC]})
        result = q.flow("close", q.key)
        proof = q.read(result["closed"]["evidence"])["governance"]
        self.assertEqual(proof["fingerprint"], audit["fingerprint"])
        self.assertIn("self_review", proof["external_gaps"])
        self.assertIn("TST-03", result["report"])
        q.commit()
        q.flow("ci")

    def test_V48_audit_uses_actual_coordination_not_plausible_filenames(self):
        q = self.q
        q.finish()
        close = q.read(".aidev/changes/" + q.key + "/delivery.json")
        before = q.git("rev-parse", "aidev-meta")
        plan = q.read(q.plan)
        q.write(q.plan, dict(plan, goal="擅自改写批准内容"))
        self.assertFalse(q.flow("audit")["ready"])
        q.git("restore", q.plan)
        for path in (
            q.plan,
            ".aidev/changes/" + q.key + "/delivery.json",
            close["evidence"],
            close["report"],
        ):
            q.git("rm", "-q", path)
            self.assertFalse(q.flow("audit")["ready"], path)
            q.git("restore", "--source=HEAD", "--staged", "--worktree", path)
        for path in (
            ".aidev/architecture/decisions/20260101-尚无批准.md",
            close["report"],
            close["evidence"],
            ".aidev/changes/" + q.key + "/evidence/v9.json",
            ".aidev/knowledge/cards/unpublished.md",
            ".aidev/reports/maintenance/" + "a" * 24 + "/v1.md",
        ):
            file = q.r / path
            raw = file.read_bytes() if file.exists() else None
            q.write(path, "{}")
            audit = q.flow("audit")
            self.assertFalse(audit["ready"], path)
            self.assertIn(path, str(audit["governance"]["findings"]))
            if raw is not None:
                file.write_bytes(raw)
            else:
                file.unlink()
        self.assertTrue(q.flow("audit")["ready"])
        self.assertEqual(before, q.git("rev-parse", "aidev-meta"))

    def test_V49_project_specific_review_and_check_evidence(self):
        q = self.q
        q.flow("cancel", q.key, {"source": "independent governance setup"})
        q.commit()
        q.git("switch", "-q", "main")
        config = q.read(".aidev/project.json")
        config.update(
            ready=False,
            standard_checks={"TST-04": ["unknown"]},
            standard_reviews=["DEV-03"],
        )
        q.write(".aidev/project.json", config)
        self.assertIn("TST-04", q.flow("baseline", fail=True)["error"])
        config["standard_checks"]["TST-04"] = ["business"]
        q.write(".aidev/project.json", config)
        q.flow("baseline")
        q.base = q.commit()
        q.key = q.flow("new", "限制票据访问", sample.PLAN)["key"]
        q.red()
        q.work()
        self.assertEqual(q.flow("cycle")["context"]["required_reviews"], ["DEV-03"])
        self.assertIn(
            "DEV-03", q.flow("review", q.key, sample.REVIEW, fail=True)["error"]
        )
        item = {"paths": ["not-reviewed.py"], "finding": "核对原始票据所有者匹配分支"}
        review = dict(sample.REVIEW, controls={"DEV-03": item})
        self.assertIn("DEV-03", q.flow("review", q.key, review, fail=True)["error"])
        item["paths"] = ["inbox.py"]
        q.flow("review", q.key, review)
        q.flow("accept", q.key, {"items": [sample.AC]})
        close = q.flow("close", q.key)["closed"]
        proof = q.read(close["evidence"])
        self.assertEqual(proof["review"]["controls"], review["controls"])
        self.assertEqual(
            proof["governance"]["observed"]["TST-04"]["business"], "passed"
        )
