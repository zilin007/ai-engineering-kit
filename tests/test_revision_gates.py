"""End-to-end regressions through the real dispatcher and protected target policy."""

import os
import subprocess
import sys
import unittest

import test_lifecycle as fixture


class GateRevisions(unittest.TestCase):
    def setUp(self):
        self.q = fixture.Lifecycle("test_V02_assertion_weakened")
        self.addCleanup(self.q.doCleanups)
        self.q.setUp()

    def test_V02_refreeze_cannot_erase_first_counterexample(self):
        q = self.q
        q.red()
        changed = (fixture.BEFORE + fixture.EXTRA).replace('"other"', '"another"')
        q.write("tests/test_inbox.py", changed)
        q.flow("red", q.key, {"reason": "调整测试输入", "proof": "验证新旧拒绝路径"})
        q.write(
            "inbox.py", fixture.FIX.replace("owner != viewer", "viewer == 'another'")
        )
        q.flow("implement", q.key, fixture.IMPLEMENT)
        q.flow("architecture", q.key, fixture.ARCH)
        denied = q.flow("verify", q.key, fail=True)
        self.assertIn("历史反例", denied["error"])
        self.assertEqual((q.r / "tests/test_inbox.py").read_text(), changed)
        q.work()
        q.flow("review", q.key, fixture.REVIEW)
        q.flow("accept", q.key, {"items": [fixture.AC]})
        q.flow("close", q.key)
        q.commit()
        q.flow("ci")

    def test_V03_V19_policy_rejects_unreviewed_inputs_and_modes(self):
        q = self.q
        q.finish()
        policy = q.r.parent / (q.uid + ".py")
        self.addCleanup(policy.unlink, missing_ok=True)
        policy.write_text(q.git("show", q.base + ":.aidev/guard.py"), encoding="utf-8")

        def check(allow, target="main"):
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(policy),
                    "--base",
                    q.base,
                    "--target",
                    target,
                    "--ledger",
                ],
                cwd=q.r,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(result.returncode == 0, allow, result)

        check(True)
        check(False, "other")
        plan = (q.r / q.plan).read_text(encoding="utf-8")
        q.write(q.plan, plan.replace("{", '{"goal":"contradictory goal",', 1))
        q.commit()
        check(False)
        q.write(q.plan, plan)
        q.write("inbox.py", fixture.OLD)
        q.commit()
        check(False)
        q.write("inbox.py", fixture.FIX)
        q.write(f".aidev/changes/{q.key}/evidence/v999.json", {"unapproved": True})
        q.commit()
        check(False)
        (q.r / ".aidev/changes" / q.key / "evidence/v999.json").unlink()
        q.commit()
        check(True)
        if os.name != "nt":
            (q.r / "inbox.py").chmod(0o755)
            q.git("update-index", "--chmod=+x", "inbox.py")
            q.git("commit", "-qm", "mode only")
            check(False)
            q.git("switch", "-q", "main")
            q.git("merge", "--ff-only", q.name)
            self.assertFalse(q.flow("integrate", q.key)["integrated"])
