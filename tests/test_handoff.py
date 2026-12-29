"""Recovery on actual local Git refs and scheduler rebindings with injected host proof."""

import json
import sys
import unittest
from pathlib import Path

import test_care as fixture

sys.path.append(str(Path(__file__).resolve().parents[1] / "kit/.aidev"))
import care
import engine
from common import git


class Handoff(unittest.TestCase):
    def setUp(self):
        q = self.q = fixture.Care()
        self.addCleanup(q.doCleanups)
        q.setUp()
        self.cfg = q.cfg

    def test_V38_registration_requires_prompt_readback_and_authority(self):
        q = self.q
        s = q.call("schedule")
        self.assertIn("intent=maintenance", s["prompt"])
        self.assertNotRegex(s["prompt"], r"\bS1[123]\b")
        for body in (None, "stale task"):
            with self.assertRaisesRegex(ValueError, "提示"):
                q.background(prompt=body)
        native = q.background()
        original = git("rev-parse", "aidev-meta")
        with self.assertRaises(ValueError):
            q.background(desk="intruder", epoch=native["epoch"])
        with self.assertRaises(ValueError):
            q.call("scan", native, actor="intruder")
        self.assertEqual(git("rev-parse", "aidev-meta"), original)

    def test_V41_legacy_prompt_migrates_in_place_and_fences_old_trigger(self):
        self.cfg["skills"] = ".aidev/skills"
        s = care.schedule(self.cfg)
        self.assertIn(".aidev/skills/aidev-sop/SKILL.md", s["prompt"])
        old = dict(
            job=s["job"],
            policy=s["policy"],
            owner="desk",
            mode="scheduled",
            epoch=5,
            native_id="sim-desk",
            workspace="simulation",
            at=s["window"],
        )
        state = dict(registration=old, cursor=self.q.base)
        event = dict(
            trigger="native",
            native_id=old["native_id"],
            epoch=old["epoch"],
            event="sim-run",
            receipt="injected readback",
        )
        self.assertEqual(care.health(state, s)["scheduling"], "prompt-changed")
        hint = care.hint(self.cfg, {"care": state})
        self.assertEqual(
            (hint["skill"], hint["action"]), ("aidev-sop", "care-register")
        )
        with self.assertRaises(ValueError):
            care.verify_origin(state, s, event, "desk")
        data = dict(
            old,
            prompt=s["prompt"],
            proof="injected readback",
            zone=s["zone"],
            next=s["next"],
        )
        rec = care.reg_update(state, s, data, "desk")
        self.assertEqual(rec["epoch"], 6)
        self.assertEqual(state["registrations"], [old])
        self.assertEqual(state["cursor"], self.q.base)
        self.assertEqual(care.health(state, s)["scheduling"], "pending-first-run")
        with self.assertRaises(ValueError):
            care.verify_origin(state, s, event, "desk")
        event["epoch"] = rec["epoch"]
        self.assertEqual(care.verify_origin(state, s, event, "desk"), "native")
        self.assertEqual(care.reg_update(state, s, data, "desk"), rec)
        self.cfg["skills"] = ".agents/skills"
        self.assertFalse(care.health(state, care.schedule(self.cfg))["registered"])

    def workspace(self, remote=False):
        uid = "a" * 32
        w = self.w = dict(
            id=uid, branch="aidev/" + uid, key="20261229-接续", base=self.q.base
        )
        git("switch", "-qc", w["branch"])
        fixture.write(".aidev/.gitignore", "/local/\n")
        fixture.write(".aidev/baseline.json", "{}")
        fixture.write(".aidev/changes/" + w["key"] + "/plan.json", json.dumps(w))
        fixture.commit()
        if remote:
            server = Path.cwd().parent / "remote.git"
            git("init", "--bare", "-q", str(server))
            git("remote", "add", "origin", str(server))
            self.cfg["coord_remote"] = "origin"
            git("branch", "aidev-meta")
            git("push", "origin", "aidev-meta")
        self.call("claim")

    def call(self, action, actor="desk", **data):
        return engine.act(self.cfg, {}, self.w, action, data, actor, None)

    def level(self):
        return engine.recovery_level(self.cfg, self.w)

    def test_V42_local_release_is_not_cross_machine_handoff(self):
        self.workspace()
        self.assertEqual(self.level(), "local_saved")
        fixture.write("user.txt", "修改中")
        self.assertEqual(self.level(), "working")
        self.call("checkpoint")
        fixture.commit()
        self.call("checkpoint")
        with self.assertRaises(ValueError):
            self.call("release", cross_machine=True)
        self.assertTrue(engine.holds(self.w, "desk"))
        self.assertFalse(self.call("release")["checkpoint"]["shared"])
        self.call("claim", actor="second")
        self.assertEqual(self.w["epoch"], 2)

    def test_V42_remote_disappearance_rejects_stale_checkpoint_before_switch(self):
        self.workspace(remote=True)
        self.call("sync")
        self.assertEqual(self.level(), "shared_verified")
        git(
            "--git-dir",
            str(Path.cwd().parent / "remote.git"),
            "update-ref",
            "-d",
            "refs/heads/" + self.w["branch"],
        )
        # The local tracking ref still exists. Release must verify the real remote.
        with self.assertRaises(ValueError):
            self.call("release", cross_machine=True)
        self.assertTrue(engine.holds(self.w, "desk"))
        git("fetch", "--prune", "origin")
        self.assertEqual(self.level(), "diverged")
        git("switch", "-q", "main")
        with self.assertRaises(ValueError):
            self.call("restore")
        self.assertEqual(git("branch", "--show-current"), "main")

    def test_V42_do_not_fall_back_to_older_shared_commit(self):
        self.workspace(remote=True)
        self.call("sync")
        shared = self.call("release", cross_machine=True)["checkpoint"]
        self.call("claim", actor="second")
        fixture.write("later.txt", "尚未共享")
        fixture.commit()
        self.call("checkpoint", actor="second")
        self.assertEqual(self.level(), "local_saved")
        git("switch", "-q", "main")
        # Simulate the receiving clone having only the previous local task ref.
        git("branch", "-f", self.w["branch"], shared["head"])
        self.assertEqual(self.level(), "diverged")
        with self.assertRaises(ValueError):
            self.call("restore")
        self.assertEqual(git("branch", "--show-current"), "main")

    def test_V42_already_checked_out_old_branch_is_fast_forwarded_before_claim(self):
        self.workspace(remote=True)
        self.call("sync")
        earlier = git("rev-parse", "HEAD")
        fixture.write("new-step.txt", "增加验证")
        latest = fixture.commit()
        self.call("sync")
        self.call("release", cross_machine=True)
        # A receiving worktree is still on the last synced revision of the branch.
        git("switch", "-q", "main")
        git("branch", "-f", self.w["branch"], earlier)
        git("switch", "-q", self.w["branch"])
        fixture.write("user.txt", "用户修改")
        self.assertTrue(engine.facts(self.cfg, {}, self.w, "second").get("restore"))
        with self.assertRaises(ValueError):
            self.call("restore", actor="second")
        self.assertEqual(git("rev-parse", "HEAD"), earlier)
        Path("user.txt").unlink()
        self.assertTrue(engine.facts(self.cfg, {}, self.w, "second").get("restore"))
        self.call("restore", actor="second")
        self.assertEqual(git("rev-parse", "HEAD"), latest)
        self.call("claim", actor="second")
        self.assertTrue(engine.holds(self.w, "second"))

    def test_V42_dirty_expired_lease_can_only_resume_on_original_workspace(self):
        self.workspace(remote=True)
        self.call("sync")
        fixture.write("user.txt", "本机尚未提交")
        self.call("checkpoint")
        self.w["claim"]["until"] = "2000-01-01T00:00:00+00:00"
        token = engine.leasefile(self.w)
        saved = token.read_bytes()
        token.unlink()
        with self.assertRaises(ValueError):
            self.call("claim", actor="second")
        token.write_bytes(saved)
        self.call("claim", actor="second")
        self.assertEqual(self.w["epoch"], 2)
        self.assertEqual(self.level(), "working")
