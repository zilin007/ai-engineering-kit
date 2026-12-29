"""Use real Git targets to exercise target movement around a late rejection or proposal."""

import datetime
import unittest

import test_care as cards
import test_care_cli as maintenance
import test_lifecycle as business


class TargetMovement(unittest.TestCase):
    def test_V05_rejected_version_arrives_after_feedback(self):
        q = business.Lifecycle("test_V05_after_integrated")
        self.addCleanup(q.doCleanups)
        q.setUp()
        q.finish()
        q.flow("ci")
        issue = q.feedback("缺失双方身份时仍能读取")
        q.flow("ci", fail=True)
        self.assertEqual(q.phase(), "feedback")
        original = q.uid
        q.git("switch", "-q", "main")
        q.git("merge", "--ff-only", q.name)
        before = q.git("rev-parse", "aidev-meta")
        self.assertEqual(q.flow("status")["target_checks"], [original])
        self.assertEqual(q.phase(), "integrate")
        self.assertEqual(q.git("rev-parse", "aidev-meta"), before)
        q.flow("care-scan", fail=True)
        result = q.flow("integrate", original)
        self.assertTrue(result["blocked"])
        self.assertFalse(result["integrated"])
        state = q.flow("status", original)
        self.assertEqual(state["rejected_landing"]["rid"], q.rid)
        self.assertEqual(state["corrections"], [original])
        self.assertEqual(state["phase"], "correct")
        self.assertEqual(state["target_checks"], [])
        self.assertNotIn("integrated", state)
        self.assertNotIn("closed", state)
        after = q.git("rev-parse", "aidev-meta")
        self.assertTrue(q.flow("integrate", original)["duplicate"])
        self.assertEqual(q.git("rev-parse", "aidev-meta"), after)

        # A separate, fully verified correction is the only way to retire the issue.
        q.base = q.git("rev-parse", "main")
        criterion = dict(
            business.PLAN["criteria"][0],
            text="身份缺失时拒绝读取",
            case="test_inbox.T.test_empty",
        )
        plan = dict(business.PLAN, corrects=original, criteria=[criterion])
        correction = q.flow("new", "补齐身份检查", plan)
        q.key = correction["key"]
        q.approve()
        q.write(
            "tests/test_inbox.py",
            business.BEFORE
            + business.EXTRA
            + "    def test_empty(self):\n        with self.assertRaises(PermissionError):\n            fetch(None, None)\n",
        )
        q.flow("red", q.key)
        q.write("inbox.py", business.FIX.replace("if owner", "if not owner or owner"))
        q.flow("implement", q.key, business.IMPLEMENT)
        q.flow("architecture", q.key, business.ARCH)
        q.flow("verify", q.key)
        q.flow("review", q.key, business.REVIEW)
        observed = dict(business.AC, evidence=criterion["case"])
        q.flow("accept", q.key, {"items": [observed]})
        q.flow("link-correction", q.key, {"id": issue, "proof": criterion["case"]})
        q.flow("close", q.key)
        q.commit()
        q.flow("ci")
        self.assertEqual(q.flow("status")["followups"], [issue])
        q.git("switch", "-q", "main")
        q.git("merge", "--ff-only", correction["branch"])
        self.assertTrue(q.flow("integrate", q.key)["integrated"])
        state = q.flow("status", original)
        self.assertEqual(state["phase"], "settled")
        self.assertEqual(state["followups"], [])
        self.assertEqual(state["corrections"], [])
        self.assertNotIn("integrated", state)

    def test_V24_original_proposal_survives_only_unrelated_target_changes(self):
        q = maintenance.CareClient(
            "test_V05_V14_V22_V24_V27_maintenance_through_client"
        )
        self.addCleanup(q.doCleanups)
        q.setUp()
        (q.root / "ticket.py").write_bytes(b"def owner(a,b):\n    return a == b\n")
        base = q.commit()
        params = q.flow("care-scan")["template"]
        params["decisions"] = {oid: cards.decide() for oid in params["decisions"]}
        card = cards.card(
            "owner",
            module="tickets",
            review_on=(datetime.date.today() + datetime.timedelta(days=90)).isoformat(),
        )
        params["decisions"][base] = cards.decide("create", card)
        params.update(audit="核对身份比较逻辑", result="新增票据读取限制")
        prepared = q.flow("care-finish", params)
        prop = q.flow("care-publish", prepared["template"])
        (q.root / "notes.md").write_bytes(b"unrelated\n")
        newer = q.commit()
        self.assertIn(prop["run"], q.flow("care-reconcile")["pending"])
        q.git("switch", "-q", "--detach", prop["branch"])
        q.flow("ci", {}, "--base", newer, ok=False)
        q.git("merge", "--no-edit", newer)
        result = q.flow("ci", {}, "--base", newer)
        self.assertEqual(result["proposal"], prop["commit"])
        self.assertEqual(result["proposals"], 1)
        self.assertEqual(q.git("rev-parse", prop["branch"]), prop["commit"])
        q.git("switch", "-q", "main")
        (q.root / "ticket.py").write_bytes(b"def owner(a,b):return True\n")
        changed = q.commit()
        q.git("switch", "-q", "--detach", prop["branch"])
        q.git("merge", "--no-edit", changed)
        q.flow("ci", {}, "--base", changed, ok=False)
