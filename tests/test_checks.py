"""V6 evaluator integration tests. Every behavioral result is produced by a real subprocess."""

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit" / ".aidev"))
sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "kit/.agents/skills/aidev-sop/scripts")
)
import verify
from checks_run import parse_report

KIT = Path(__file__).resolve().parents[1] / "kit" / ".aidev"

OLD = """def export(owner, viewer):
    return 'document'
"""
FIX = """def export(owner, viewer):
    if owner != viewer:
        raise PermissionError
    return 'document'
"""
OWNER = """from orders import export
import unittest

class Export(unittest.TestCase):
    def test_owner(self):
        self.assertEqual(export('A','A'), 'document')
"""
FOREIGN = """
    def test_foreign(self):
        with self.assertRaises(PermissionError):
            export('A','B')
"""
COMPAT = """
    def test_keyword(self):
        self.assertEqual(export(owner='A', viewer='A'), 'document')
"""
REVIEW = {
    "decision": "passed",
    "boundaries": "orders remains the sole exporter",
    "consumers": "export(owner, viewer) remains callable",
    "evidence": ["orders.py / export signature"],
}


def write(path, data):
    f = Path(path)
    f.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        f.write_bytes(data.encode())
    else:
        f.write_bytes(json.dumps(data, ensure_ascii=False).encode())


def git(*args):
    return subprocess.check_output(["git", *args], text=True, encoding="utf-8").strip()


def commit(message="snapshot"):
    git("add", "-A")
    git("commit", "-qm", message)
    return git("rev-parse", "HEAD")


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="工程 with spaces ")
        self.addCleanup(tmp.cleanup)
        root = Path.cwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, root)
        git("init", "-q", "-b", "main")
        git("config", "core.autocrlf", "false")
        git("config", "user.name", "aidev test")
        git("config", "user.email", "aidev@example.invalid")
        git("config", "commit.gpgsign", "false")
        git("config", "core.hooksPath", str(Path.cwd() / "empty"))
        Path(".aidev/tools").mkdir(parents=True)
        for f in ("unittest_report.py", "node_report.mjs"):
            shutil.copyfile(KIT / "tools" / f, Path(".aidev/tools") / f)
        write(".aidev/.gitignore", "local/\n")
        write("orders.py", OLD)
        write("tests/test_orders.py", OWNER)
        self.c = {
            "modules": {"orders": ["orders.py", "tests/*", "README.md"]},
            "checks": {
                "api": {
                    "kind": "acceptance",
                    "argv": [
                        "@python",
                        ".aidev/tools/unittest_report.py",
                        "-s",
                        "tests",
                    ],
                }
            },
            "exceptions": [],
            "boundaries": [],
            "protected_tests": ["tests/*"],
            "sensitive": [],
        }
        self.p = {
            "key": "20260710-限制读取",
            "kind": "fix",
            "modules": ["orders"],
            "scope": ["orders.py", "tests/*"],
            "specs": [],
            "design_change": False,
            "criteria": [
                {
                    "id": "AC",
                    "text": "他人请求拒绝",
                    "check": "api",
                    "case": "test_orders.Export.test_foreign",
                    "test_file": "tests/test_orders.py",
                }
            ],
        }

    def test_V28_detect_git_line_ending_conversion_before_freeze_and_review(self):
        self.base()
        git("config", "core.autocrlf", "true")
        test = "tests/test_orders.py"
        write(test, (OWNER + FOREIGN).replace("\n", "\r\n"))
        with self.assertRaisesRegex(ValueError, "CRLF.*test_orders.py"):
            verify.freeze(self.c, self.p)
        write(test, OWNER + FOREIGN)
        write("orders.py", FIX.replace("\n", "\r\n"))
        with self.assertRaisesRegex(ValueError, "CRLF.*orders.py"):
            verify.architecture(self.c, self.p, REVIEW)
        git("config", "core.autocrlf", "false")
        write(".git/info/attributes", "orders.py text eol=lf\n")
        with self.assertRaisesRegex(ValueError, "CRLF.*orders.py"):
            verify.architecture(self.c, self.p, REVIEW)
        write(".git/info/attributes", "orders.py -text\n")
        self.assertIn("orders.py", verify.architecture(self.c, self.p, REVIEW)["paths"])

    def base(self):
        commit("base")
        b = verify.baseline(self.c)
        write(".aidev/baseline.json", b)
        self.p["base"] = commit("reviewed baseline")
        return b

    def freeze(self):
        self.base()
        write("tests/test_orders.py", OWNER + FOREIGN)
        return verify.freeze(self.c, self.p)

    def test_V02_frozen_assertion_cannot_be_replaced_by_same_id(self):
        red = self.freeze()
        write(
            "tests/test_orders.py",
            OWNER
            + FOREIGN.replace(
                "with self.assertRaises(PermissionError):", "if True:"
            ).replace("'A','B'", "'A','A'"),
        )
        with self.assertRaisesRegex(ValueError, "原始测试"):
            verify.run(self.c, self.p, red)
        with self.assertRaisesRegex(ValueError, "未重现"):
            verify.freeze(self.c, self.p)
        write("tests/test_orders.py", OWNER + FOREIGN)
        write("orders.py", FIX)
        with self.assertRaisesRegex(ValueError, "需明确架构"):
            verify.architecture(self.c, self.p, {})
        self.assertIn("orders.py", verify.architecture(self.c, self.p, REVIEW)["paths"])
        self.assertEqual(verify.run(self.c, self.p, red)["passed"], ["AC"])

    def test_V02_overlay_freezes_fixtures_and_replays_on_old_tree(self):
        self.base()
        write("tests/test_orders.py", OWNER + FOREIGN)
        write("tests/fixture.txt", "frozen values")
        self.p["fixtures"] = ["tests/fixture.txt"]
        write("orders.py", FIX)
        red = verify.freeze(self.c, self.p)
        self.assertEqual(red["failed"], ["AC"])
        self.assertEqual(Path("orders.py").read_text(), FIX)
        write("tests/fixture.txt", "rewritten")
        with self.assertRaisesRegex(ValueError, "夹具"):
            verify.run(self.c, self.p, red)

    def test_V02_case_name_requires_correct_file(self):
        self.base()
        write("tests/test_orders.py", OWNER + FOREIGN)
        write("tests/other.py", "# not a test\n")
        self.p["criteria"][0]["test_file"] = "tests/other.py"
        with self.assertRaises(ValueError):
            verify.freeze(self.c, self.p)

    def test_V02_revised_test_still_red_but_misses_original_case(self):
        original = self.freeze()
        write("tests/test_orders.py", OWNER + FOREIGN.replace("'A','B'", "'A','C'"))
        revised = verify.freeze(self.c, self.p)
        revised["preserved"] = [original]
        write("orders.py", FIX.replace("owner != viewer", "viewer == 'C'"))
        with self.assertRaisesRegex(ValueError, "历史反例"):
            verify.run(self.c, self.p, revised)
        write("orders.py", FIX)
        result = verify.run(self.c, self.p, revised)
        self.assertEqual(result["preserved_replay"][0]["failed_on_base"], ["AC"])
        self.assertIn("'A','C'", Path("tests/test_orders.py").read_text())
        original["frozen_inputs"]["tests/test_orders.py"] = "YWJj"
        with self.assertRaisesRegex(ValueError, "摘要"):
            verify.run(self.c, self.p, revised)

    def test_V02_unexpected_success_cannot_prove_old_failure(self):
        self.base()
        write(
            "tests/test_orders.py",
            OWNER
            + """
    @unittest.expectedFailure
    def test_foreign(self):
        self.assertTrue(True)
""",
        )
        with self.assertRaisesRegex(ValueError, "执行异常"):
            verify.freeze(self.c, self.p)

    def test_V02_do_not_load_material_excluded_from_snapshot(self):
        for directory in ("changes", "reports"):
            write(".aidev/" + directory + "/ignore.py", "raise RuntimeError()")
        self.c["checks"]["prepare"] = dict(
            kind="prepare",
            argv=[
                "@python",
                "-c",
                "from pathlib import Path; assert not list(Path('.aidev').rglob('ignore.py'))",
            ],
        )
        red = self.freeze()
        write("orders.py", FIX)
        self.assertEqual(verify.run(self.c, self.p, red)["passed"], ["AC"])

    def test_V10_V18_docs_cannot_stand_in_for_implementation(self):
        self.freeze()
        self.p["scope"].append("README.md")
        write("README.md", "document only")
        with self.assertRaisesRegex(ValueError, "缺少实现"):
            verify.architecture(self.c, self.p, REVIEW)
        write("orders.py", FIX)
        for review in (
            dict(REVIEW, evidence=["unknown-file.py"]),
            dict(REVIEW, boundaries="边界验证失败"),
        ):
            with self.assertRaisesRegex(ValueError, "架构"):
                verify.architecture(self.c, self.p, review)

    def test_V17_required_consumer_cannot_use_an_exception(self):
        self.c["checks"]["client"] = dict(
            self.c["checks"]["api"],
            kind="consumer",
            argv=self.c["checks"]["api"]["argv"] + ["-p", "consumer.py"],
        )
        write("tests/consumer.py", OWNER.replace("'document'", "'changed-contract'"))
        self.c["exceptions"] = [
            dict(
                check="client",
                case="consumer.Export.test_owner",
                owner="team",
                until="2099-01-01",
                approval="ticket",
                reason="legacy",
                mitigation="pinned API",
            )
        ]
        red = self.freeze()
        write("orders.py", FIX)
        with self.assertRaisesRegex(ValueError, "必需消费者"):
            verify.run(self.c, self.p, red, consumer_checks=["client"])

    def test_V03_target_only_records_cannot_pass_and_revert_retested(self):
        red = self.freeze()
        write(".aidev/reports/delivery/object/v1.md", "records only")
        with self.assertRaises(ValueError):
            verify.run(self.c, self.p, red)
        write("orders.py", FIX)
        commit()
        self.assertEqual(verify.run(self.c, self.p, red)["passed"], ["AC"])
        write("orders.py", OLD)
        commit()
        with self.assertRaises(ValueError):
            verify.run(self.c, self.p, red)

    def test_V10_reuse_existing_failing_test_and_limit_debt(self):
        write("tests/test_orders.py", OWNER + FOREIGN)
        with self.assertRaises(ValueError):
            verify.baseline(self.c)
        until = dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=7)
        self.c["exceptions"] = [
            {
                "check": "api",
                "case": self.p["criteria"][0]["case"],
                "owner": "team A",
                "reason": "legacy incident",
                "until": until.isoformat(),
                "approval": "fixture decision",
                "mitigation": "disable exports",
            }
        ]
        self.assertEqual(len(self.base()["debt"]), 1)
        red = verify.freeze(self.c, self.p)
        write("orders.py", FIX)
        self.assertEqual(
            verify.architecture(self.c, self.p, REVIEW)["paths"], ["orders.py"]
        )
        self.assertEqual(verify.run(self.c, self.p, red)["debt"], [])
        write("orders.py", FIX.replace("return 'document'", "return ''"))
        with self.assertRaises(ValueError):
            verify.run(self.c, self.p, red)
        self.c["exceptions"][0]["until"] = "2001-01-01"
        with self.assertRaisesRegex(ValueError, "到期"):
            verify.baseline(self.c)

    def test_V10_docs_do_not_invent_automated_pass(self):
        self.base()
        self.p.update(
            kind="docs",
            criteria=[{"id": "doc", "text": "记录正式入口"}],
            scope=["README.md", "orders.py"],
        )
        write("README.md", "# 测试文档\n说明正式入口。\n")
        review = dict(REVIEW, evidence=["README.md"])
        self.assertEqual(
            verify.architecture(self.c, self.p, review)["paths"], ["README.md"]
        )
        out = verify.run(self.c, self.p, {})
        self.assertTrue(out["requires_observation"])
        self.assertEqual(out["checks"], {})
        write("orders.py", FIX)
        with self.assertRaises(ValueError):
            verify.architecture(self.c, self.p, review)

    def test_V17_keyword_consumer_and_api_change(self):
        self.c["checks"]["client"] = {
            "kind": "consumer",
            "argv": self.c["checks"]["api"]["argv"][:],
        }
        write("tests/test_orders.py", OWNER + COMPAT)
        self.base()
        write("tests/test_orders.py", OWNER + COMPAT + FOREIGN)
        red = verify.freeze(self.c, self.p)
        write("orders.py", FIX.replace("viewer", "reader"))
        with self.assertRaisesRegex(ValueError, "不兼容"):
            verify.architecture(self.c, self.p, REVIEW)
        with self.assertRaisesRegex(ValueError, "运行错误"):
            verify.run(self.c, self.p, red)
        write("orders.py", FIX)
        self.assertIn(
            "test_orders.Export.test_keyword",
            verify.run(self.c, self.p, red)["checks"]["client"]["report"]["passed"],
        )

    def test_V18_scope_boundary_design_and_multispec(self):
        spec1 = ".aidev/specs/export.md"
        spec2 = ".aidev/specs/audit.md"
        current = ".aidev/architecture/current.md"
        decision = f".aidev/architecture/decisions/{self.p['key']}.md"
        for f in (spec1, spec2, current):
            write(f, "# 原版\n原有规则。\n")
        self.c["boundaries"] = [
            {"module": "orders", "id": "no_mail", "pattern": "^import mail"}
        ]
        self.freeze()
        write("orders.py", FIX + "import mail\n")
        with self.assertRaisesRegex(ValueError, "违反架构"):
            verify.architecture(self.c, self.p, REVIEW)
        write("orders.py", FIX)
        write("other.py", "print(1)\n")
        with self.assertRaisesRegex(ValueError, "路径"):
            verify.architecture(self.c, self.p, REVIEW)
        Path("other.py").unlink()
        write(current, "# 约束\n读取前核验身份。\n")
        with self.assertRaises(ValueError):
            verify.architecture(self.c, self.p, REVIEW)
        self.p.update(design_change=True, specs=[spec1, spec2])
        reviewed = dict(
            REVIEW,
            materials={
                current: "读取前核验身份",
                decision: "保留关键字，访问拒绝前不产生文件",
                spec1: "本人可以正常读取",
                spec2: "跨租户拒绝事件保留审计",
            },
        )
        write(spec1, "本人可以正常读取。\n")
        write(spec2, "# 仅改标题\n原有规则。\n\n")
        write(decision, "保留关键字，访问拒绝前不产生文件。\n")
        with self.assertRaisesRegex(ValueError, "实质更新"):
            verify.architecture(self.c, self.p, reviewed)
        write(spec2, "跨租户拒绝事件保留审计。\n")
        with self.assertRaisesRegex(ValueError, "摘录"):
            verify.architecture(self.c, self.p, REVIEW)
        self.assertIn(spec2, verify.architecture(self.c, self.p, reviewed)["paths"])
        for fake in ("# 跨租户拒绝事件保留审计", "<!--跨租户拒绝事件保留审计-->"):
            write(spec2, fake + "\n新的正文与摘录无关。\n")
            with self.assertRaisesRegex(ValueError, "摘录"):
                verify.architecture(self.c, self.p, reviewed)

    def test_V17_sensitive_paths_require_actual_consumer_check(self):
        self.c["sensitive"] = ["orders.py"]
        self.c["checks"]["clients"] = {
            "kind": "contract",
            "argv": self.c["checks"]["api"]["argv"][:],
        }
        self.freeze()
        write("orders.py", FIX)
        for record in (
            REVIEW,
            dict(REVIEW, consumer_checks=["missing"]),
            dict(REVIEW, consumer_checks=["api"]),
        ):
            with self.assertRaisesRegex(ValueError, "consumer"):
                verify.architecture(self.c, self.p, record)
        facts = verify.architecture(
            self.c, self.p, dict(REVIEW, consumer_checks=["clients"])
        )
        self.assertEqual(facts["sensitive"], ["orders.py"])

    def test_V10_refactor_uses_unchanged_behavior(self):
        self.base()
        self.p["kind"] = "refactor"
        self.p["criteria"][0].update(
            case="test_orders.Export.test_owner", text="本人可读"
        )
        red = verify.freeze(self.c, self.p)
        self.assertEqual(red["failed"], [])
        write(
            "orders.py",
            OLD.replace("return 'document'", "value='document'\n    return value"),
        )
        self.assertEqual(verify.run(self.c, self.p, red)["passed"], ["AC"])

    def test_V19_cannot_rewrite_tools_or_policy(self):
        red = self.freeze()
        write(".aidev/project.json", {})
        write("orders.py", FIX)
        with self.assertRaisesRegex(ValueError, "受保护"):
            verify.architecture(self.c, self.p, REVIEW)
        self.c["checks"]["api"]["argv"] = ["@python", "-c", "print(1)"]
        with self.assertRaisesRegex(ValueError, "策略"):
            verify.run(self.c, self.p, red)

    def test_empty_skipped_error_or_missing_report_fail(self):
        for src in (
            "",
            "import missing_package\n",
            OWNER.replace(
                "self.assertEqual", "self.skipTest('no')\n        self.assertEqual"
            ),
        ):
            write("tests/test_orders.py", src)
            with self.assertRaises(ValueError):
                verify.baseline(self.c)
        self.c["checks"]["api"]["argv"] = ["@python", "-c", "print('all ok')"]
        with self.assertRaises(ValueError):
            verify.baseline(self.c)

    def test_junit_reports_and_duplicate_case(self):
        for invalid in (
            b"<testsuite tests='2'><testcase name='ok'/></testsuite>",
            b"<testsuite failures='1'><testcase name='ok'/></testsuite>",
            b"<testsuite><testcase name='ok'><skipped/><failure/></testcase></testsuite>",
        ):
            with self.assertRaises(ValueError):
                parse_report(invalid, "junit")
        parsed = parse_report(
            b"<testsuite><testcase file='tests/file.py' name='ok'/></testsuite>",
            "junit",
        )
        self.assertEqual(parsed["files"]["ok"], "tests/file.py")
        with self.assertRaisesRegex(ValueError, "缺少来源"):
            verify._bind(
                dict(id="AC", case="ok", test_file="tests/file.py"),
                {"passed": ["ok"], "failed": []},
            )
        with self.assertRaisesRegex(ValueError, "报告字段重复"):
            parse_report(
                b'{"failed":["leak"],"failed":[],"passed":["leak"],"skipped":[]}',
                "json",
            )
        self.assertEqual(
            parse_report(
                b"<testsuite><testcase classname='m' name='ok'/></testsuite>", "junit"
            )["passed"],
            ["m.ok"],
        )
        with self.assertRaises(ValueError):
            parse_report(
                b"<testsuite><testcase name='dup'/><testcase name='dup'/></testsuite>",
                "junit",
            )

    @unittest.skipUnless(shutil.which("node"), "Node not installed")
    def test_node_test_adapter(self):
        self.c["checks"]["api"]["argv"] = [
            "node",
            ".aidev/tools/node_report.mjs",
            "tests/orders.mjs",
        ]
        write(
            "tests/orders.mjs",
            "import test from 'node:test';import assert from 'node:assert/strict';test('works',()=>assert.equal(1,1));\n",
        )
        b = verify.baseline(self.c)
        self.assertEqual(
            b["checks"]["api"]["report"]["passed"], ["tests/orders.mjs::works"]
        )
        write(
            "tests/orders.mjs",
            "import test from 'node:test';import assert from 'node:assert/strict';test('works',()=>assert.equal(1,2));\n",
        )
        with self.assertRaises(ValueError):
            verify.baseline(self.c)
