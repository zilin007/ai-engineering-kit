"""Full public CLI and actual Git branches, isolated subprocesses, independent behavior checks."""

from pathlib import Path
import subprocess
import sys
import json
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OLD = 'def fetch(owner, viewer):\n    return "ticket"\n'
FIX = 'def fetch(owner, viewer):\n    if owner != viewer:\n        raise PermissionError\n    return "ticket"\n'
BEFORE = """import unittest
from inbox import fetch
class T(unittest.TestCase):
    def test_own(self):
        self.assertEqual(fetch(owner="me",viewer="me"), "ticket")
"""
EXTRA = """    def test_reject(self):
        with self.assertRaises(PermissionError):
            fetch("me","other")
"""
PLAN = dict(
    kind="fix",
    goal="拒绝越权",
    non_goals=["不改外部契约"],
    risk="跨身份读取数据",
    rollback="还原到已验证版本",
    modules=["inbox"],
    scope=["inbox.py", "tests/*"],
    design_change=False,
    specs=[],
    criteria=[
        dict(
            id="ac",
            text="抛出 PermissionError",
            check="business",
            case="test_inbox.T.test_reject",
            test_file="tests/test_inbox.py",
            red=True,
        )
    ],
    tasks=[dict(id="t", text="修复票据读取")],
)
IMPLEMENT = dict(
    tasks={"t": "inbox.py fetch 判断身份"},
    summary="限制访问",
    risks="远端未验",
    lessons="身份比较必须区分大小写",
)
ARCH = dict(
    decision="passed",
    boundaries="inbox 内部完成授权",
    consumers="原有位置和关键字方式兼容",
    evidence=["inbox.py:fetch"],
)
REVIEW = dict(approved=True, mode="self", findings="复查权限和用户相等时的路径")
AC = dict(
    id="ac",
    status="passed",
    actual="PermissionError before return",
    evidence="test_inbox.T.test_reject",
    consistent=True,
)


class Lifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="V6 工程 ")
        self.addCleanup(tmp.cleanup)
        self.r = Path(tmp.name)
        self.run_cmd(sys.executable, "-B", ROOT / "install.py", self.r)
        for k, v in [
            ("user.name", "Tester"),
            ("user.email", "test@example.invalid"),
            ("commit.gpgsign", "false"),
            ("core.autocrlf", "false"),
            ("core.hooksPath", str(self.r / "none")),
        ]:
            self.git("config", k, v)
        self.actor = "first"
        self.write("inbox.py", OLD)
        self.write("tests/test_inbox.py", BEFORE)
        c = self.read(".aidev/project.json")
        c.update(
            modules={"inbox": ["inbox.py", "tests/*"]},
            protected_tests=["tests/*"],
            checks={
                "business": dict(
                    kind="acceptance",
                    argv=["@python", ".aidev/tools/unittest_report.py", "-s", "tests"],
                )
            },
        )
        self.write(".aidev/project.json", c)
        self.write(".aidev/product.md", "本人限定票据授权")
        self.write(".aidev/architecture/current.md", "无状态函数接口，认证在上游完成。")
        self.write(".aidev/architecture/modules.md", "inbox 负责读取，禁止跨身份。")
        self.commit()
        self.flow("baseline")
        self.base = self.commit()
        out = self.flow("new", "拒绝越权", PLAN)
        self.key = out["key"]
        self.uid = out["id"]
        self.name = out["branch"]
        self.plan = out["plan"]

    def write(self, p, t):
        f = self.r / p
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes(
            (t if isinstance(t, str) else json.dumps(t, ensure_ascii=False)).encode()
        )

    def read(self, p):
        return json.loads((self.r / p).read_bytes())

    def run_cmd(self, *args):
        result = subprocess.run(
            list(map(str, args)),
            cwd=self.r,
            capture_output=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result.stdout.strip()

    def git(self, *args):
        return self.run_cmd("git", *args)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def flow(self, action, key=None, body=None, fail=False):
        args = [
            sys.executable,
            "-B",
            ".aidev/flow.py",
            action,
            "--actor",
            self.actor,
            "--input",
            "-",
        ]
        if key:
            args.insert(4, key)
        if action == "ci":
            args.extend(["--base", self.base])
        r = subprocess.run(
            args,
            cwd=self.r,
            input=json.dumps(body or {}),
            encoding="utf-8",
            capture_output=True,
            timeout=90,
        )
        self.assertEqual(bool(r.returncode), fail, (action, r.stdout, r.stderr))
        x = json.loads(r.stdout)
        self.assertIs(x["ok"], not fail)
        return x

    def approve(self):
        version = self.flow("propose", self.key)["version"]
        self.flow(
            "approve",
            self.key,
            dict(
                version=version,
                human=True,
                by="fixture-owner",
                source="test:approved",
                decision="approve",
                reply="同意所展示的方案",
            ),
        )
        return version

    def red(self):
        self.approve()
        self.write("tests/test_inbox.py", BEFORE + EXTRA)
        self.flow("red", self.key)

    def phase(self):
        return self.flow("status", self.key)["phase"]

    def work(self):
        self.write("inbox.py", FIX)
        self.flow("implement", self.key, IMPLEMENT)
        self.flow("architecture", self.key, ARCH)
        result = self.flow("advance", self.key)
        self.assertEqual(result["completed"], ["verify"])

    def reviewed(self):
        self.red()
        self.work()
        self.flow("review", self.key, REVIEW)

    def finish(self):
        self.reviewed()
        self.flow("accept", self.key, {"items": [AC]})
        result = self.flow("advance", self.key)
        self.assertEqual(result["completed"], ["close"])
        self.rid = result["next"]["closed"]["rid"]
        self.commit()

    def feedback(self, text):
        return self.flow(
            "feedback",
            body={
                "rid": self.rid,
                "text": text,
                "source": "user reply",
                "blocking": True,
            },
        )["issue"]["id"]

    def test_V01_invalid_observations_block_until_rerun(self):
        self.reviewed()
        self.flow(
            "accept",
            self.key,
            {"items": [dict(AC, actual="人工检查未通过，跨租户仍能导出")]},
            True,
        )
        self.assertEqual(self.phase(), "checks")
        self.flow("close", self.key, fail=True)
        self.flow("verify", self.key)
        self.flow("review", self.key, REVIEW)
        self.flow("accept", self.key, {"items": [AC]})
        self.flow("close", self.key)
        self.assertEqual(self.phase(), "report")

    def test_V02_assertion_weakened(self):
        self.red()
        self.write("inbox.py", OLD + "# no implementation\n")
        self.write(
            "tests/test_inbox.py",
            BEFORE
            + '    def test_reject(self):\n        self.assertEqual(fetch("me","me"), "ticket")\n',
        )
        self.flow("implement", self.key, IMPLEMENT)
        self.flow("architecture", self.key, ARCH)
        self.assertIn("测试", self.flow("verify", self.key, fail=True)["error"])
        self.assertEqual(self.phase(), "checks")

    def test_V03_full_ci_squash_and_rollback(self):
        self.finish()
        self.assertEqual(self.flow("ci")["checks"], "replayed")
        self.git("switch", "-q", "main")
        self.git("merge", "--squash", self.name)
        self.commit()
        self.assertTrue(self.flow("integrate", self.key)["integrated"])
        rev = self.git("rev-parse", "aidev-meta")
        self.assertTrue(self.flow("integrate", self.key)["duplicate"])
        self.assertEqual(self.git("rev-parse", "aidev-meta"), rev)
        self.write("inbox.py", OLD)
        self.commit()
        self.assertFalse(self.flow("integrate", self.key)["integrated"])
        self.assertNotIn("integrated", self.flow("status", self.key))

    def test_V03_docs_only_then_real_pick(self):
        self.finish()
        self.git("switch", "-q", "-c", "bad", self.base)
        self.git("checkout", self.name, "--", ".aidev/changes", ".aidev/reports")
        self.commit()
        self.flow("ci", fail=True)
        self.git("switch", "-q", "main")
        self.git("merge", "--ff-only", "bad")
        self.assertFalse(self.flow("integrate", self.key)["integrated"])
        self.git("checkout", self.name, "--", "inbox.py", "tests")
        self.commit()
        self.assertTrue(self.flow("integrate", self.key)["integrated"])

    def test_V04_rejection_cannot_be_overwritten(self):
        self.red()
        self.work()
        self.flow("review", self.key, dict(REVIEW, approved=False))
        self.flow("review", self.key, REVIEW, True)
        self.assertEqual(self.phase(), "feedback")

    def test_V05_V27_independent_feedback(self):
        self.finish()
        self.flow("ci")
        a = self.feedback("越权未完全解决")
        b = self.feedback("缺少边界测试")
        self.flow(
            "receipt", body=dict(rid=self.rid, reader="operator", proof="明确已读回复")
        )
        self.flow("ci", fail=True)
        for key in [a, b]:
            self.flow("triage", self.key, dict(id=key, plan="补验证"))
        self.write("inbox.py", FIX.replace("owner != viewer", "viewer != owner"))
        self.flow("implement", self.key, IMPLEMENT)
        self.flow("architecture", self.key, ARCH)
        self.flow("verify", self.key)
        self.flow(
            "resolve",
            self.key,
            dict(id=b, fix="补充边界验证", proof="复验通过，结果已留存"),
        )
        self.assertEqual(self.phase(), "resolve")
        r = self.flow("reports")["reports"][0]
        self.assertFalse(r["archived"])
        self.assertEqual(r["issues"], [a])
        self.flow("review", self.key, REVIEW, True)
        self.flow(
            "resolve",
            self.key,
            dict(id=a, fix="核实原权限逻辑", proof="复测相等与不相等"),
        )
        self.flow("review", self.key, REVIEW)
        self.flow("accept", self.key, dict(items=[AC]))
        closed = self.flow("close", self.key)
        self.assertEqual(closed["closed"]["version"], 2)
        self.commit()
        self.flow("ci")

    def test_V07_V09_status_readonly_and_route_collision(self):
        rev = self.git("rev-parse", "aidev-meta")
        r = self.flow("status", body={"readonly": True})
        self.assertEqual(r["phase"], "consult")
        self.assertEqual(rev, self.git("rev-parse", "aidev-meta"))
        name = ".agents/skills/aidev-sop/references/routes.json"
        rules = self.read(name)
        rules["routes"][2]["priority"] = rules["routes"][1]["priority"]
        self.write(name, rules)
        self.flow("status", fail=True)

    def test_V08_V15_pause_survives_claim_and_checkpoint(self):
        self.approve()
        for _ in range(3):
            self.flow("red", self.key, fail=True)
        self.assertEqual(self.phase(), "pause")
        self.commit()
        self.flow("release", self.key)
        self.actor = "second"
        self.flow("claim", self.key)
        self.flow("checkpoint", self.key, dict(note="普通说明"))
        self.assertEqual(self.phase(), "pause")
        self.flow("unblock", self.key, dict(kind="retry", proof="证明准备完成"), True)
        self.write("tests/test_inbox.py", BEFORE + EXTRA)
        self.flow("unblock", self.key, dict(kind="retry", proof="补充真实反例"))
        self.assertEqual(self.phase(), "red")
        self.flow(
            "pause", self.key, dict(kind="user", reason="人要求暂停", wake="人同意恢复")
        )
        self.flow("unblock", self.key, dict(kind="user", proof="自查通过"), True)
        self.assertEqual(self.phase(), "pause")

    def test_V11_V12_resume_after_red(self):
        self.red()
        p = self.read(self.plan)
        p["implementer"] = "second"
        self.write(self.plan, p)
        self.commit()
        self.flow("release", self.key)
        self.git("switch", "-q", "main")
        self.actor = "second"
        self.assertEqual(self.flow("status")["action"], "restore")
        self.flow("restore", self.uid)
        self.flow("claim", self.uid)
        self.assertEqual(self.phase(), "work")
        p["risk"] = "不同权限"
        self.write(self.plan, p)
        self.assertEqual(self.phase(), "draft")
        self.flow("propose", self.key)
        self.assertEqual(self.phase(), "approval")

    def test_V13_same_name_and_multiple_work(self):
        self.commit()
        self.git("switch", "-q", "main")
        self.flow("new", "拒绝越权", dict(PLAN, parallel=True), True)
        second = self.flow("new", "另一需求", dict(PLAN, parallel=True))
        self.assertNotEqual(second["id"], self.uid)
        self.commit()
        self.git("switch", "-q", "main")
        self.assertEqual(self.flow("status")["phase"], "choose")

    def test_V14_V16_outbox(self):
        self.finish()
        d = dict(rid=self.rid, channel="current thread")
        op = self.flow("send-intent", body=d)
        self.assertTrue(op["send"])
        self.assertFalse(self.flow("send-intent", body=d)["send"])
        self.flow(
            "send-result",
            body=dict(d, key=op["operation"]["key"], state="unknown", proof="timeout"),
        )
        self.assertFalse(self.flow("send-intent", body=d)["send"])
        self.flow(
            "send-result",
            body=dict(
                d,
                key=op["operation"]["key"],
                state="confirmed",
                proof="channel supplied event id",
            ),
        )
        self.assertEqual(self.phase(), "waiting")
        self.assertFalse(self.git("status", "--porcelain"))
        self.git("switch", "-q", "main")
        self.flow("new", "新任务", PLAN)

    def test_V05_after_integrated(self):
        self.finish()
        self.git("switch", "-q", "main")
        self.git("merge", "--ff-only", self.name)
        self.feedback("实际需要处理其他身份")
        self.assertEqual(self.phase(), "correct")
        response = self.flow("new", "追加纠正", dict(PLAN, corrects=self.uid))
        self.assertNotEqual(response["id"], self.uid)


if __name__ == "__main__":
    unittest.main()
