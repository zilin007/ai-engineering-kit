"""Public single-Skill contract, progressive dispatch and fail-closed governance."""

import json
import hashlib
import unittest
import test_lifecycle as sample

KIT = sample.ROOT / "kit"
SKILL = KIT / ".agents/skills/aidev-sop"


class Package(unittest.TestCase):
    def test_V31_single_package_all_resources(self):
        self.assertEqual(list(KIT.rglob("SKILL.md")), [SKILL / "SKILL.md"])
        for f in (
            "scripts/flow.py",
            "scripts/dispatcher.py",
            "assets/templates/project.json",
            "assets/templates/standards/acceptance.md",
            "references/project/bootstrap.md",
        ):
            self.assertTrue((SKILL / f).is_file(), f)

    def test_V32_route_coverage(self):
        book = json.loads((SKILL / "references/routes.json").read_text(encoding="utf8"))
        self.assertEqual((len(book["routes"]), len(book["events"])), (28, 36))
        # Compare the control surface of 48cbb6bd, excluding only retired owners.
        surface = {k: book[k] for k in ("routes", "autonomous", "cycle")}
        surface["events"] = sorted(book["events"])
        payload = json.dumps(surface, sort_keys=True, ensure_ascii=False).encode()
        self.assertEqual(
            hashlib.sha256(payload).hexdigest(),
            "a169527c82e2204baa9572551eed192eb850fab7a1fe7d57d76053068cc06244",
        )
        self.assertEqual(book["skill"], "aidev-sop")
        actions = {r["action"] for r in book["routes"]} | set(book["events"])
        self.assertEqual(set(book["actions"]), actions)
        refs = set()
        for action, rule in book["actions"].items():
            self.assertIn(
                rule["executor"], {"agent", "script", "host", "wait", "human"}, action
            )
            self.assertIn(
                rule["lifecycle"],
                {"project", "change", "maintenance", "shared"},
                action,
            )
            refs.update(rule["references"])
        self.assertEqual(
            refs,
            {
                f.relative_to(SKILL).as_posix()
                for f in (SKILL / "references").rglob("*.md")
            },
        )


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.q = sample.Lifecycle("test_V11_V12_resume_after_red")
        self.q.setUp()
        self.addCleanup(self.q.doCleanups)

    def cycle(self, previous=None, data=None, fail=False, **params):
        if previous:
            params["submit"] = dict(ticket=previous["ticket"], data=data)
        return self.q.flow("cycle", None, params, fail)

    def check_packet(self, packet, action, kind, *refs):
        self.assertEqual(
            (packet["action"], packet["next_kind"], packet["skill"]),
            (action, kind, "aidev-sop"),
        )
        self.assertEqual(
            packet["references"], ["references/" + r + ".md" for r in refs]
        )
        for name in packet["references"]:
            self.assertIn(
                (SKILL / name).read_text(encoding="utf8"), packet["instructions"]
            )
        self.assertEqual(
            packet["instructions"],
            "\n\n".join(
                (SKILL / ref).read_text(encoding="utf8") for ref in packet["references"]
            ),
        )

    def test_V33_only_applicable_procedures_and_no_agent_written_gates(self):
        q = self.q
        before = q.git("rev-parse", "aidev-meta")
        read = self.cycle(intent="consult")
        self.assertFalse(read["submit_allowed"])
        self.assertEqual(read["required_followups"], [])
        self.assertEqual(q.git("rev-parse", "aidev-meta"), before)
        ask = self.cycle()
        self.check_packet(ask, "approve", "human", "change/proposal")
        self.assertTrue(ask["submit_allowed"])
        self.assertEqual(ask["completed"], ["propose"])
        q.approve()
        self.check_packet(
            self.cycle(), "red", "agent", "change/implementation", "review/quality"
        )
        q.write("tests/test_inbox.py", sample.BEFORE + sample.EXTRA)
        impl = self.cycle(self.cycle(), {})
        self.check_packet(impl, "implement", "agent", "change/implementation")
        q.write("inbox.py", sample.FIX)
        arch = self.cycle(impl, sample.IMPLEMENT)
        self.check_packet(
            arch, "architecture", "agent", "review/architecture", "review/quality"
        )
        rev = self.cycle(arch, sample.ARCH)
        self.check_packet(rev, "review", "agent", "review/code", "review/quality")
        self.assertEqual(rev["completed"], ["architecture", "verify"])
        self.assertEqual(self.cycle(arch, sample.ARCH)["next_kind"], "continue")
        self.assertEqual(self.cycle()["action"], "review")

    def test_V34_tampering_reference_asset_and_runtime_blocks_write(self):
        q = self.q
        old = q.git("rev-parse", "aidev-meta")
        for file in (
            "references/review/code.md",
            "assets/templates/product.md",
            "scripts/verify.py",
        ):
            name = ".agents/skills/aidev-sop/" + file
            path = q.r / name
            q.write(name, path.read_text(encoding="utf8") + "\n# changed\n")
            self.assertIn("基线", self.cycle(fail=True)["error"])
            q.git("restore", name)
        (q.r / ".agents/skills/aidev-sop/references/change/design.md").unlink()
        self.assertIn("强制规程", self.cycle(fail=True)["error"])
        self.assertEqual(old, q.git("rev-parse", "aidev-meta"))

    def test_V35_automatic_verify_failure_repair_and_retry(self):
        q = self.q
        q.red()
        q.write("inbox.py", sample.OLD + "# ineffective fix\n")
        arch = self.cycle(self.cycle(), sample.IMPLEMENT)
        fail = self.cycle(arch, sample.ARCH)
        self.assertEqual((fail["action"], fail["failed_action"]), ("repair", "verify"))
        self.assertIn("references/review/quality.md", fail["references"])
        self.assertFalse(fail["submit_allowed"])
        self.assertIn("references/change/implementation.md", fail["references"])
        q.write("inbox.py", sample.FIX)
        impl = self.cycle()
        self.assertEqual(impl["action"], "implement")
        arch = self.cycle(impl, sample.IMPLEMENT)
        self.assertEqual(self.cycle(arch, sample.ARCH)["action"], "review")

    def test_V36_new_actor_auto_recovers_cannot_replay_prior_ticket(self):
        q = self.q
        q.red()
        stale = self.cycle()
        q.commit()
        q.flow("release", q.key)
        q.git("switch", "-q", "main")
        q.actor = "second"
        resume = self.cycle()
        self.assertEqual(resume["completed"], ["restore", "claim"])
        self.assertEqual(resume["persistence"]["level"], "local_saved")
        self.assertTrue(resume["view"]["approved"])
        self.check_packet(resume, "implement", "agent", "change/implementation")
        self.cycle(stale, sample.IMPLEMENT, fail=True)
        self.assertEqual(self.cycle()["ticket"], resume["ticket"])

    def test_V37_design_before_frozen_approval_and_edit_invalidates(self):
        q = self.q
        q.write(
            q.plan,
            dict(q.read(q.plan), design_change=True, specs=[".aidev/specs/a.md"]),
        )
        request = self.cycle()
        self.check_packet(
            request, "design", "agent", "change/design", "change/proposal"
        )
        data = dict(
            impact="协议影响",
            options="兼容层或迁移",
            decision="保留兼容层",
            rollback="恢复旧协议",
        )
        frozen = self.cycle(request, data)
        self.assertEqual(frozen["completed"], ["design", "propose"])
        self.assertEqual(frozen["next_kind"], "human")
        proposal = frozen["context"]["approval_request"]
        self.assertEqual(proposal["design"]["version"], proposal["version"])
        q.write(
            str((q.r / q.plan).with_name("design.md").relative_to(q.r)), "更改原决定"
        )
        self.cycle(
            frozen,
            dict(
                version=proposal["version"],
                decision="approve",
                reply="同意",
                human=True,
                by="test owner",
                source="fixture",
                simulation=True,
            ),
            fail=True,
        )
        self.assertEqual(self.cycle()["action"], "design")

    def test_V39_obligations_on_reentry_and_unknown_send(self):
        q = self.q
        q.finish()
        pending = self.cycle()
        self.assertEqual(pending["next_kind"], "host")
        self.assertEqual(
            pending["required_followups"], self.cycle()["required_followups"]
        )
        self.assertIn(
            "care-register", {x["action"] for x in pending["required_followups"]}
        )
        self.assertIn(q.rid, {x.get("rid") for x in pending["required_followups"]})
        q.flow("send-intent", None, dict(rid=q.rid, channel="injected-channel"))
        follow = self.cycle()["required_followups"]
        self.assertEqual(
            [x["action"] for x in follow if x.get("rid") == q.rid], ["reconcile-send"]
        )
        self.assertFalse(self.cycle()["submit_allowed"])

    def test_V39_control_retry_resumes_without_reissuing_pause(self):
        request = self.cycle(intent="pause")
        data = dict(kind="user", reason="暂停开发", wake="收到用户明确恢复")
        self.assertEqual(self.cycle(request, data, intent="pause")["action"], "unblock")
        duplicate = self.cycle(request, data, intent="pause")
        self.assertEqual(
            (duplicate["next_kind"], duplicate["intent"]), ("continue", "resume")
        )
        self.assertEqual(self.cycle(intent=duplicate["intent"])["action"], "unblock")

    def test_V39_maintenance_reports_survive_paused_work_and_preview_limit(self):
        import sys

        sys.path.insert(0, str(SKILL / "scripts"))
        sys.path.insert(1, str(KIT / ".aidev"))
        self.addCleanup(sys.path.remove, str(SKILL / "scripts"))
        self.addCleanup(sys.path.remove, str(KIT / ".aidev"))
        import dispatcher

        reports = {str(i): dict(kind="maintenance") for i in range(11)}
        meta = dict(
            reports=reports,
            effects={"a": dict(rid="0", state="unknown", channel="mock/123")},
        )
        items = dispatcher.followups(
            meta,
            dict(corrections=["business"]),
            dict(pause={"kind": "user"}),
            "stop",
            "desk",
            "maintenance",
        )
        self.assertEqual(len(items), 11)
        self.assertEqual(items[0]["channel"], "mock/123")
        self.assertEqual({item["rid"] for item in items}, set(reports))
