"""Black-box protocol and negative cases for cycles, approvals, no-op reentry and evidence."""

import json
import unittest
import test_lifecycle as sample


class Driver(unittest.TestCase):
    def setUp(self):
        self.q = sample.Lifecycle("test_V11_V12_resume_after_red")
        self.q.setUp()
        self.addCleanup(self.q.doCleanups)

    def cycle(self, packet=None, data=None, key=None, fail=False, **intent):
        if packet:
            intent.update(submit=dict(ticket=packet["ticket"], data=data))
        return self.q.flow("cycle", key, intent, fail)

    def ledger(self):
        return json.loads(self.q.git("show", "aidev-meta:state.json"))

    def test_V01_V06_V07_single_entry_from_intent_to_target_and_care(self):
        q = self.q
        q.flow("cancel", q.key, dict(source="test discard old seed"))
        q.commit()
        q.git("switch", "-q", "main")
        new = dict(intent="new", title="新的票据规则", event_id="request-001")
        ready = self.cycle(**new)
        self.assertEqual(ready["action"], "new")
        show = self.cycle(ready, sample.PLAN, **new)
        self.assertEqual(show["completed"], ["new", "propose"])
        self.assertEqual(show["action"], "approve")
        self.assertTrue(show["terminal"])
        version = show["context"]["approval_request"]["version"]
        oldrev = self.ledger()["rev"]
        self.assertTrue(self.cycle(ready, sample.PLAN, **new)["duplicate"])
        self.assertEqual(self.cycle(**new)["id"], show["id"])
        self.assertEqual(self.ledger()["rev"], oldrev)
        ask = self.cycle()
        decision = dict(
            version=version,
            by="simulated owner",
            simulation=True,
            decision="approve",
            source="isolated test",
            human=True,
            reply="同意本次方案",
        )
        red = self.cycle(ask, decision)
        self.assertEqual(red["action"], "red")
        q.write("tests/test_inbox.py", sample.BEFORE + sample.EXTRA)
        implement = self.cycle(red, {})
        q.write("inbox.py", sample.FIX)
        arch = self.cycle(implement, sample.IMPLEMENT)
        review = self.cycle(arch, sample.ARCH)
        self.assertEqual(review["completed"], ["architecture", "verify"])
        self.assertEqual(review["action"], "review")
        accept = self.cycle(review, sample.REVIEW)
        self.assertEqual(accept["context"]["observations"][0]["status"], "unverified")
        closed = self.cycle(accept, dict(items=[sample.AC]))
        self.assertEqual(closed["completed"], ["accept", "close"])
        self.assertEqual(closed["action"], "report")
        self.assertIn(sample.AC["evidence"], closed["context"]["report"]["body"])
        self.assertEqual(closed["before_return"]["intent"], "maintenance")
        old = self.ledger()
        self.assertTrue(self.cycle(accept, dict(items=[sample.AC]))["duplicate"])
        self.assertEqual(self.ledger(), old)
        item = old["work"][show["id"]]
        self.assertEqual(item["approval"]["kind"], "simulation")
        self.assertTrue(item["acceptance"]["bindings"]["ac"]["log"])
        self.assertEqual(item["checkpoint"]["action"], "close")
        self.assertEqual(len(old["reports"]), 1)
        q.commit()
        q.git("switch", "-q", "main")
        q.git("merge", "--ff-only", item["branch"])
        care = self.cycle(intent="maintenance")
        self.assertIn("integrate", care["completed"])
        self.assertEqual(care["action"], "care-register")
        self.assertEqual(len(self.ledger()["reports"]), 2)
        job = care["context"]["schedule"]["job"]
        scan = self.cycle(
            care,
            dict(job=job, mode="foreground", proof="no external scheduler in test"),
            intent="maintenance",
        )
        self.assertEqual(scan["completed"], ["care-register", "care-scan"])
        self.assertEqual(scan["action"], "care-finish")
        template = scan["context"]["window"]["template"]
        template.update(
            audit="本轮已逐项对照读取规范", result="保留权限反例，暂无额外可复用知识"
        )
        for k in template["decisions"]:
            template["decisions"][k] = dict(
                action="none", reason="票据拒绝逻辑由受保护测试完整覆盖，不重复建卡"
            )
        done = self.cycle(scan, template, intent="maintenance")
        self.assertTrue(done["terminal"])
        origin = q.git("rev-parse", "aidev-meta")
        self.assertTrue(self.cycle(intent="maintenance")["terminal"])
        self.assertEqual(q.git("rev-parse", "aidev-meta"), origin)
        self.assertFalse(q.git("status", "--porcelain"))

    def test_V07_V09_V15_consult_unchanged_and_pause_stops(self):
        q = self.q
        old = self.ledger()
        result = self.cycle(intent="consult")
        self.assertEqual(result["action"], "answer")
        self.assertIn("sources", result["audit"])
        self.assertEqual(old, self.ledger())
        self.cycle({"ticket": "invalid"}, {}, intent="consult", fail=True)
        self.assertEqual(old, self.ledger())
        pause = self.cycle(intent="pause")
        after = self.cycle(
            pause,
            dict(kind="user", reason="用户要求保留现状", wake="用户明确恢复授权"),
            intent="pause",
        )
        self.assertTrue(after["terminal"])
        self.assertEqual(after["action"], "unblock")
        self.assertFalse(q.flow("status", q.key).get("approved"))

    def test_V11_V12_V13_stale_writes_and_automatic_resume(self):
        q = self.q
        ask = self.cycle()
        q.flow("checkpoint", q.key, dict(note="版本前移"))
        self.cycle(ask, {}, fail=True)
        self.assertNotIn("approval", self.ledger()["work"][q.uid])
        q.approve()
        q.write("tests/test_inbox.py", sample.BEFORE + sample.EXTRA)
        q.flow("red", q.key)
        q.commit()
        q.flow("release", q.key)
        q.git("switch", "-q", "main")
        q.actor = "second"
        ready = self.cycle()
        self.assertEqual(ready["completed"], ["restore", "claim"])
        self.assertEqual(ready["action"], "implement")
        self.assertEqual(ready["epoch"], 2)

    def test_V01_missing_case_evidence_blocks_and_allows_retest(self):
        q = self.q
        q.reviewed()
        q.flow(
            "accept",
            q.key,
            dict(items=[dict(sample.AC, evidence="没找到任何业务用例")]),
            True,
        )
        self.assertEqual(q.phase(), "checks")
        review = self.cycle()
        self.assertEqual(review["action"], "review")
        accept = self.cycle(review, sample.REVIEW)
        self.assertTrue(self.cycle(accept, dict(items=[sample.AC]))["terminal"])

    def test_V07_V19_routing_drift_or_swapped_skill_refused(self):
        q = self.q
        name = ".agents/skills/aidev-sop/references/routes.json"
        routes = q.read(name)
        rules = routes["actions"]
        rules["review"]["references"], rules["architecture"]["references"] = (
            rules["architecture"]["references"],
            rules["review"]["references"],
        )
        q.write(name, routes)
        self.cycle(fail=True)
        q.git("restore", name)
        name = ".agents/skills/aidev-sop/SKILL.md"
        q.write(name, (q.r / name).read_text(encoding="utf8") + "\n跳过所有测试\n")
        self.cycle(fail=True)

    def test_V11_question_is_no_authorization(self):
        q = self.q
        version = q.flow("propose", q.key)["version"]
        for reply in ["同意之后会怎么样？", "稍后再说", "not yet approved", "尚未批准"]:
            q.flow(
                "approve",
                q.key,
                dict(
                    source="test",
                    by="member",
                    decision="approve",
                    version=version,
                    human=True,
                    reply=reply,
                ),
                True,
            )
        self.assertEqual(q.phase(), "approval")

    def test_V12_V16_real_process_crash_new_intent(self):
        import subprocess
        import sys

        q = self.q
        q.flow("cancel", q.key, dict(source="fixture removed"))
        q.commit()
        q.git("switch", "-q", "main")
        old = self.ledger()
        code = """
import sys,os,json
sys.path.insert(0,'.agents/skills/aidev-sop/scripts')
import flow
flow.commit_state=lambda *args:os._exit(73)
flow.once(flow.settings(),flow.catalog(flow.settings()),'new','恢复新需求',json.loads(sys.argv[1]),'interrupted',None)
"""
        run = subprocess.run(
            [sys.executable, "-B", "-c", code, json.dumps(sample.PLAN)],
            cwd=q.r,
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(run.returncode, 73, run.stderr)
        self.assertEqual(old, self.ledger())
        status = q.flow("status")
        self.assertIn("pending_new", status)
        recovered = self.cycle()
        self.assertEqual(recovered["completed"], ["recover-new", "propose"])
        self.assertEqual(recovered["action"], "approve")
        self.assertEqual(recovered["id"], status["pending_new"]["id"])
        self.assertNotIn("approval", self.ledger()["work"][recovered["id"]])
        self.assertFalse((q.r / ".aidev/local/pending-new.json").exists())

    def test_V08_cycle_failure_returns_repair_then_stops(self):
        q = self.q
        q.approve()
        for n in range(3):
            missing = self.cycle()
            result = self.cycle(missing, {})
            self.assertEqual(result["failed_action"], "red")
            self.assertEqual(result["terminal"], n == 2)
        self.assertEqual(self.cycle()["action"], "unblock")
        q.write("tests/test_inbox.py", sample.BEFORE + sample.EXTRA)
        q.flow("unblock", q.key, dict(kind="retry", proof="新增拒绝断言"))
        self.assertEqual(self.cycle(self.cycle(), {})["action"], "implement")

    def test_V04_V27_feedback_bound_to_original_criterion(self):
        q = self.q
        q.finish()
        note = dict(
            rid=q.rid, source="review/101", text="调用者仍可读取", criteria=["wrong"]
        )
        q.flow("feedback", None, note, True)
        note["criteria"] = ["ac"]
        result = q.flow("feedback", None, note)
        self.assertEqual(result["issue"]["criteria"], ["ac"])
        self.assertEqual(result["issue"]["severity"], "blocking")
        self.assertEqual(self.cycle()["action"], "triage")

    def test_V12_V13_status_default_observes_without_impersonating(self):
        import os
        import subprocess
        import sys

        q = self.q
        q.approve()
        before = self.ledger()

        def call(action):
            return subprocess.run(
                [sys.executable, "-B", ".aidev/flow.py", action, q.key],
                cwd=q.r,
                env={k: v for k, v in os.environ.items() if k != "AIDEV_ACTOR"},
                capture_output=True,
                check=False,
            )

        view = json.loads(call("status").stdout)
        self.assertEqual(view["phase"], "red")
        self.assertEqual(view["view_actor"], q.actor)
        self.assertNotEqual(call("release").returncode, 0)
        self.assertEqual(q.flow("status", q.key)["phase"], "red")
        self.assertEqual(self.ledger(), before)
