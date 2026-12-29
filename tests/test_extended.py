"""Adversarial public controls and two independent git clones; no host credentials."""

import unittest
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile
import sys
import test_lifecycle as sample

sys.path.insert(0, str(sample.ROOT / "kit" / ".aidev"))
sys.path.insert(0, str(sample.ROOT / "kit/.agents/skills/aidev-sop/scripts"))
import engine
import reports
import flow


class Policy(unittest.TestCase):
    def test_V01_all_conflicts_and_omissions(self):
        w = dict(quality=dict(result=dict(passed=["ac"])), review={"snapshot": "x"})
        for change in (
            "未通过",
            {},
            *(
                dict(sample.AC, **row)
                for row in [
                    dict(status="failed"),
                    dict(status="unverified"),
                    dict(consistent=False),
                    dict(status=True),
                    dict(consistent="true"),
                    dict(actual="未验证，现场不可用"),
                    dict(actual="failed"),
                    dict(evidence=""),
                    dict(evidence="现场复验失败，仍能导出"),
                ]
            ),
        ):
            with self.subTest(change=change):
                with self.assertRaises((ValueError, KeyError)):
                    engine.accept(w, sample.PLAN, {"items": [change]})
        self.assertTrue(engine.accept(w, sample.PLAN, {"items": [sample.AC]})["passed"])

    def test_V04_V05_feedback_escalation_survives_retry(self):
        m = {"issues": {}}
        w = {"id": "x", "candidate": "c", "closed": {"rid": "v1"}}

        def note(actor, blocking, origin):
            return reports.issue(m, w, "还需要限制导出", actor, "v1", blocking, origin)

        note("first", False, "chat/1")
        self.assertIn("closed", w)
        block = note("first", True, "chat/2")
        self.assertNotIn("closed", w)
        self.assertEqual(note("other", True, "chat/2"), block)
        self.assertEqual(reports.pending(m, w), [block])
        self.assertEqual(len(m["issues"]), 2)
        self.assertEqual(w["superseded"], [{"rid": "v1"}])

    def test_V07_routes_determinism_terminal_paths(self):
        root = sample.ROOT / "kit" / ".agents/skills"
        rules = json.loads(
            (root / "aidev-sop/references/routes.json").read_text(encoding="utf-8")
        )
        reachable = {rules["skill"]}
        for case in rules["routes"]:
            flag = case["when"]
            self.assertEqual(flow.choose(rules, {flag: True})["action"], case["action"])
            self.assertIn(case["action"], rules["actions"])
            if case["action"] in rules["autonomous"]:
                self.assertEqual(case["on_error"], "bounded-repair")
        self.assertTrue(set(rules["events"]) <= rules["actions"].keys())
        self.assertEqual(reachable, {p.name for p in root.glob("aidev-*")})
        self.assertEqual(reachable, {"aidev-sop"})
        with self.assertRaises(ValueError):
            flow.choose(rules, {"no such action": True})

    def test_V27_archive_read_feedback_hold(self):
        m = {"work": {}, "reports": {}, "effects": {}, "issues": {}}
        rid, r = reports.initial(m, "maintenance", None, "结果一", "维护结果")
        self.assertFalse(reports.overview(m)[0]["archived"])
        reports.action(
            m, "receipt", dict(rid=rid, reader="reader", proof="用户确认阅毕"), "user"
        )
        self.assertFalse(reports.overview(m)[0]["archived"])
        m["receipts"][rid][0]["at"] = (
            datetime.now(timezone.utc) - timedelta(days=181)
        ).isoformat()
        self.assertTrue(reports.overview(m)[0]["archived"])
        r["hold"] = True
        self.assertFalse(reports.overview(m)[0]["archived"])
        r["hold"] = False
        reports.issue(m, None, "主线尚未落地", "human", rid)
        self.assertFalse(reports.overview(m)[0]["archived"])
        self.assertIn(rid, m["reports"])


class Extended(unittest.TestCase):
    def setUp(self):
        self.q = sample.Lifecycle("test_V11_V12_resume_after_red")
        self.q.setUp()
        self.addCleanup(self.q.doCleanups)

    def test_V12_V11_handoff_before_red_mid_work_after_accept(self):
        q = self.q
        approved = q.approve()

        def transfer(who, phase):
            q.commit()
            q.flow("release", q.key)
            q.git("switch", "-q", "main")
            q.actor = who
            incoming = q.flow("status")
            self.assertEqual(incoming["id"], q.uid)
            self.assertEqual(incoming["action"], "restore")
            q.flow("restore", q.uid)
            q.flow("claim", q.uid)
            restored = q.flow("status")
            self.assertEqual(restored["proposal"], approved)
            self.assertTrue(restored["approved"])
            self.assertEqual(restored["phase"], phase)

        transfer("second", "red")
        q.write("tests/test_inbox.py", sample.BEFORE + sample.EXTRA)
        q.flow("red", q.key)
        q.write("inbox.py", sample.OLD + "# partial implementation\n")
        transfer("first", "work")
        self.assertIn("partial implementation", (q.r / "inbox.py").read_text())
        q.work()
        q.flow("review", q.key, sample.REVIEW)
        q.flow("accept", q.key, {"items": [sample.AC]})
        transfer("second", "delivery")
        self.assertEqual(q.flow("advance", q.uid)["completed"], ["close"])
        q.commit()
        q.flow("ci")
        self.assertEqual(q.git("log", "--format=%s", "aidev-meta").count(" approve"), 1)

    def test_V27_log_expiry_and_report_holds(self):
        import os

        q = self.q
        q.finish()
        path = q.r / ".aidev/local/logs/run-retain.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"sensitive fixture")
        expired = (datetime.now(timezone.utc) - timedelta(days=31)).timestamp()
        os.utime(path, (expired, expired))
        keep = dict(rid=q.rid, hold=True, reason="事故复查保留", source="team decision")
        saved = q.flow("report-hold", None, keep)
        self.assertEqual(len(saved["history"]), 1)
        self.assertEqual(len(q.flow("report-hold", None, keep)["history"]), 1)
        result = q.flow("reports")
        self.assertIn(q.rid, result["active"])
        self.assertTrue(result["reports"][0]["hold"])
        self.assertEqual(result["log_review"]["due"], [path.name])
        self.assertNotIn("sensitive fixture", str(result))
        self.assertTrue(path.exists())
        q.flow("report-hold", None, dict(keep, hold=False, reason=""), True)
        released = q.flow(
            "report-hold", None, dict(keep, hold=False, reason="事故复查完成")
        )
        self.assertEqual(len(released["history"]), 2)
        self.assertFalse(q.flow("reports")["reports"][0]["hold"])

    def test_V11_rejected_decision_and_scope(self):
        q = self.q
        v = q.flow("propose", q.key)["version"]
        item = dict(
            version=v,
            human=True,
            by="person",
            decision="approve",
            source="test:approval",
            reply="不同意",
        )
        q.flow("approve", q.key, item, True)
        for reply in ("", None, "no", "先别实施"):
            q.flow("approve", q.key, dict(item, reply=reply), True)
        q.flow("approve", q.key, dict(item, reply="yes", decision="rejected"), True)
        q.flow("approve", q.key, dict(item, reply="yes", version="old"), True)
        q.flow("approve", q.key, dict(item, reply="yes"))
        terms = q.read(q.plan)
        q.write(q.plan, json.dumps(terms, indent=2) + "\n\n")
        self.assertEqual(q.phase(), "red")
        terms["criteria"][0]["text"] = "原权限变化"
        q.write(q.plan, terms)
        self.assertEqual(q.phase(), "draft")

    def test_V12_V13_real_remote_checkpoint_transfer(self):
        q = self.q
        q.flow("cancel", q.key, {"source": "test:separate project"})
        q.commit()
        q.git("switch", "-q", "main")
        # Independent project, without pre-existing shared state.
        temp = tempfile.TemporaryDirectory(prefix="裸 remote 工程 ")
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        bare = home / "remote.git"
        q.run_cmd("git", "init", "--bare", "--initial-branch=main", bare)
        q.git("remote", "add", "origin", str(bare))
        q.git("push", "origin", "main")
        q.run_cmd("git", "clone", bare, home / "left")
        q.r = home / "left"

        def identity():
            q.git("config", "user.name", "Fixture")
            q.git("config", "user.email", "a@example.invalid")
            q.git("config", "core.autocrlf", "false")
            q.git("config", "commit.gpgsign", "false")

        identity()
        c = q.read(".aidev/project.json")
        c.update(coord_remote="origin", ready=False)
        q.write(".aidev/project.json", c)
        q.flow("baseline")
        q.commit()
        q.git("push", "origin", "main")
        q.key = q.flow("new", "克隆交接", sample.PLAN)["key"]
        q.red()
        q.commit()
        q.run_cmd("git", "clone", bare, home / "right")
        q.r = home / "right"
        identity()
        self.assertEqual(q.flow("status")["phase"], "restore")
        q.flow("restore", q.key, fail=True)
        q.r = home / "left"
        q.flow("checkpoint", q.key, {"note": "已确认原缺陷，准备修复"})
        q.flow("sync", q.key)
        cp = q.flow("release", q.key)["checkpoint"]
        self.assertTrue(cp["shared"])
        self.assertEqual(cp["note"], "已确认原缺陷，准备修复")
        q.r = home / "right"
        q.actor = "second"
        q.flow("restore", q.key)
        q.flow("claim", q.key)
        self.assertEqual(q.phase(), "work")
        q.work()
        q.r = home / "left"
        q.actor = "first"
        q.flow("checkpoint", q.key, fail=True)

    def test_V03_cherry_pick_and_contradictory_docs(self):
        q = self.q
        q.finish()
        tip = q.git("rev-parse", "HEAD")
        q.git("switch", "-q", "main")
        q.git("cherry-pick", "-x", tip)
        self.assertTrue(q.flow("integrate", q.key)["integrated"])
        self.assertNotEqual(tip, q.git("rev-parse", "HEAD"))

    def test_V04_feedback_after_release_reopened_by_new_holder(self):
        q = self.q
        q.finish()
        q.flow("release", q.key)
        q.actor = "new"
        q.feedback("另一个调用方报告了错误")
        self.assertEqual(q.phase(), "claim")
        q.flow("claim", q.key)
        self.assertEqual(q.phase(), "feedback")
        q.flow("ci", fail=True)

    def test_V07_catalog_removal(self):
        q = self.q
        path = ".agents/skills/aidev-sop/references/routes.json"
        book = q.read(path)
        book["routes"] = [x for x in book["routes"] if x["when"] != "architecture"]
        q.write(path, book)
        q.flow("audit", fail=True)

    def test_V15_cancel_cannot_resume_by_accident(self):
        q = self.q
        q.flow("cancel", q.key, dict(source="user cancels"))
        q.flow("checkpoint", q.key, dict(note="ordinary note"))
        self.assertEqual(q.phase(), "cancelled")
        q.flow("propose", q.key, fail=True)
        q.flow("reopen", q.key, dict(source="user asks to resume"))
        self.assertEqual(q.phase(), "draft")
