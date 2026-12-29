"""Actual V6 dispatch + Git ledger. Native receipts are injected, not real provider runs."""

import copy
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1] / "kit/.agents/skills/aidev-sop"
sys.path.insert(0, str(SKILL / "scripts"))
import care
from common import commit_state, git, read_state

KIT = SKILL / "assets/templates"


def write(name, text):
    out = Path(name)
    out.parent.mkdir(exist_ok=True, parents=True)
    out.write_bytes(text.encode())


def commit():
    git("add", "-A")
    git("commit", "-qm", "fixture")
    return git("rev-parse", "HEAD")


def card(key="invoice", **changes):
    return {
        "id": key,
        "title": "同人票据读取",
        "module": "order",
        "body": "拒绝他人读取",
        "applies": "只适用于票据模块",
        "counterexample": "先转小写会破坏隔离",
        "verify": "重放 owner='Z' 与 viewer='z'",
        "links": [],
        "review_on": "2031-02-03",
        "replaces": "",
        **changes,
    }


def decide(action="none", item=None):
    obj = {"action": action, "reason": "只涉及夹具或例行文字"}
    if item is not None:
        obj.update(card=item, reason="票据授权有关键风险")
    if action == "defer":
        obj.update(until="2032-06-01", reason="等待接口合同确认")
    return obj


class Care(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="工程 沉淀 ")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "project"
        root.mkdir()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(root)
        self.time = dt.datetime(2026, 7, 7, 9, tzinfo=dt.timezone.utc)
        fake = patch.object(care, "clock", side_effect=lambda: self.time)
        fake.start()
        self.addCleanup(fake.stop)
        self.cfg = {
            "ready": True,
            "project_id": "forms",
            "target": "main",
            "timezone": "+08:00",
            "coord_remote": "",
            "lease_minutes": 10,
        }
        git("init", "-qb", "main")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.invalid")
        git("config", "core.autocrlf", "false")
        care.POLICY.parent.mkdir(parents=True)
        shutil.copyfile(KIT / "policy/maintenance.json", care.POLICY)
        write("README.md", "sample\n")
        self.base = commit()

    def call(self, action, data=None, actor="desk", key=None):
        name = "care-" + action
        old, m = read_state(self.cfg)
        snapshot = copy.deepcopy(m)
        result = care.dispatch(self.cfg, m, name, key, data or {}, actor)
        if name in care.READ:
            self.assertEqual(m, snapshot)
        if m != snapshot:
            commit_state(self.cfg, old, m, actor, name)
        return result

    def scanned(self, **opts):
        scan = self.call("scan", opts)
        p = scan["template"]
        p.update(audit="逐笔核对文件和来源范围", result="已经检查规则与预期一致")
        p["decisions"] = {k: decide() for k in p["decisions"]}
        return p

    def background(self, desk="desk", **extra):
        obj = self.call("schedule")
        data = {
            "job": obj["job"],
            "mode": "scheduled",
            "native_id": "sim-" + desk,
            "next": obj["next"],
            "zone": obj["zone"],
            "prompt": obj["prompt"],
            "workspace": "simulation",
            "proof": "injected readback",
        }
        data.update(extra)
        reg = self.call("register", data, desk)
        return {
            "trigger": "native",
            "epoch": reg["epoch"],
            "native_id": reg["native_id"],
            "receipt": "injected provider receipt",
            "event": "injected-1",
        }

    def advance(self):
        return self.call("finish", self.scanned())

    def proposal(self, item=None):
        self.advance()
        write("orders.py", "def order(): return 12\n")
        source = commit()
        p = self.scanned()
        p["decisions"][source] = decide("create", item or card())
        return self.call("finish", p)

    def publish(self):
        prepared = self.proposal()
        return self.call("publish", prepared["template"])

    def activate(self):
        result = self.publish()
        git("merge", "--ff-only", result["branch"])
        self.assertTrue(self.call("reconcile")["landed"])
        self.advance()
        return result

    def test_V20_background_overdue_foreground_does_not_cover(self):
        native = self.background()
        self.assertEqual(self.call("status")["scheduling"], "pending-first-run")
        with self.assertRaises(ValueError):
            self.call("scan", {**native, "receipt": ""})
        self.call("finish", self.scanned(**native))
        before = git("rev-parse", "aidev-meta")
        self.assertEqual(self.call("scan", native)["status"], "duplicate")
        self.assertEqual(git("rev-parse", "aidev-meta"), before)
        self.assertEqual(self.call("status")["scheduling"], "run-recorded")
        self.time += dt.timedelta(days=7)
        self.advance()
        status = self.call("status")
        self.assertFalse(status["due"])
        self.assertEqual(status["scheduling"], "overdue")
        self.assertLess(status["last_background"], status["last_foreground"])
        self.call(
            "fail", {**native, "event": "another", "reason": "宿主无仓库访问权限"}
        )
        self.assertEqual(self.call("status")["scheduling"], "background-failed")

    def test_V21_timezone_mirror_fencing(self):
        first = self.background()
        job = self.call("schedule")["job"]
        self.cfg.update(timezone="-08:00", provider="github")
        self.assertEqual(job, self.call("schedule")["job"])
        self.assertEqual(self.call("status")["scheduling"], "policy-changed")
        with self.assertRaises(ValueError):
            self.call("scan", first)
        with self.assertRaises(ValueError):
            self.background("B", epoch=1)
        second = self.background("B", epoch=1, handover="旧端已停用，记录 #2")
        self.assertEqual(second["epoch"], 2)
        with self.assertRaises(ValueError):
            self.call("scan", first)
        p = self.call("scan", second, "B")
        self.assertEqual(list(p["sources"]), [self.base])
        with self.assertRaises(ValueError):
            self.call("scan", actor="desk")
        self.time += dt.timedelta(minutes=12)
        later = self.call("scan", {"takeover": p["run"]}, "desk")
        self.assertGreater(later["epoch"], p["epoch"])
        with self.assertRaises(ValueError):
            self.call(
                "fail",
                {"reason": "迟到的写者", "run": p["run"], "epoch": p["epoch"]},
                "B",
            )

    def test_V22_gap_and_mixed_commit(self):
        self.advance()
        write("a.py", "print(1)\n")
        write(".aidev/reports/maintenance/log/v1.md", "# 报告\n")
        source = commit()
        before = git("rev-parse", "aidev-meta")
        info = self.call("audit")
        self.assertEqual(info["sources"][source]["paths"], ["a.py"])
        self.assertEqual(git("rev-parse", "aidev-meta"), before)
        p = self.scanned()
        with self.assertRaises(ValueError):
            self.call("finish", {**p, "decisions": {}})
        with self.assertRaises(ValueError):
            self.call("finish", {**p, "gap": "无法查看历史"})
        self.assertEqual(self.call("status")["cursor"], self.base)
        self.call("finish", p)
        self.assertEqual(self.call("status")["cursor"], source)

    def test_V23_defer_four_windows_one_alert(self):
        for i in range(4):
            p = self.scanned(trigger="event", event=str(i))
            if i == 0:
                p["decisions"][self.base] = decide("defer")
            self.assertEqual(self.call("finish", p)["status"], "pending")
            self.time += dt.timedelta(days=7)
        m = read_state(self.cfg)[1]
        self.assertEqual(len(m["reports"]), 1)
        self.assertEqual(len(m["care"]["runs"]), 4)
        self.assertEqual(len(m["care"]["deferred"]), 1)
        self.assertIn(self.base, self.call("status")["deferred"])

    def test_V24_proposal_pinned_reconcile_partial_then_squash(self):
        prepared = self.proposal()
        before = git("rev-parse", "aidev-meta")
        advance = self.call("publish", prepared["template"])
        branch = advance["branch"]
        self.assertEqual(git("status", "--porcelain"), "")
        self.assertEqual(
            len(git("diff", "--name-only", "HEAD", branch).splitlines()), 2
        )
        # Simulate an interrupted write after publication, with a stale read of local coordination.
        replay = json.loads(git("show", before + ":state.json"))
        restored = care.dispatch(
            self.cfg, replay, "care-publish", None, prepared["template"], "desk"
        )
        self.assertEqual(restored["commit"], advance["commit"])
        self.assertEqual(self.call("scan")["status"], "pending")
        self.assertFalse(self.call("search", key="票据")["hits"])
        git("checkout", branch, "--", ".aidev/knowledge/cards/invoice.md")
        commit()
        self.assertEqual(self.call("reconcile")["landed"], [])
        self.assertFalse(self.call("search", key="票据")["hits"])
        git("merge", "--squash", branch)
        commit()
        self.assertEqual(self.call("reconcile")["landed"], [advance["run"]])
        self.assertTrue(self.call("search", key="票据")["hits"])
        self.assertEqual(self.call("reconcile")["landed"], [])

    def test_V25_cancelled_expired_and_immutable_query(self):
        self.activate()
        write(".aidev/changes/20260213-取消操作/design.md", "# 取消的方案\n春风草案甲")
        write(".aidev/changes/20260213-取消操作/state.json", '{"cancelled":true}')
        commit()
        self.assertFalse(self.call("search", key="春风")["hits"])
        self.assertEqual(
            self.call("search", {"history": True}, key="春风")["hits"][0]["status"],
            "historical",
        )
        self.assertTrue(
            self.call("graph", key="invoice")["graph"]["module:order"]["incoming"]
        )
        before = git("rev-parse", "aidev-meta")
        self.time = self.time.replace(year=2031, month=3)
        self.assertFalse(self.call("search", key="票据")["hits"])
        self.assertIn(
            "due",
            self.call("search", {"history": True}, key="票据")["hits"][0]["reasons"],
        )
        self.assertIn("card:invoice", self.call("audit")["due_cards"])
        self.assertEqual(before, git("rev-parse", "aidev-meta"))
        self.assertFalse(Path(".aidev/local").exists())

    def test_V26_ordinary_revert_and_history_rewrite(self):
        self.activate()
        self.assertTrue(self.call("search", key="票据")["hits"])
        Path("orders.py").unlink()
        commit()
        self.assertFalse(self.call("search", key="票据")["hits"])
        self.assertIn(
            "changed:orders.py",
            self.call("audit")["due_cards"]["card:invoice"]["reasons"],
        )
        git("switch", "-qc", "other", self.base)
        self.cfg["target"] = "main"
        git("branch", "-f", "main", self.base)
        self.assertEqual(self.call("scan")["status"], "incomplete")
        self.assertIn("gap", self.call("audit"))

    def test_unverified_delivery_blocked(self):
        write(".aidev/changes/20260710-票据/delivery.json", "{}")
        oid = commit()
        p = self.scanned()
        p["decisions"][oid] = decide("create", card())
        with self.assertRaisesRegex(ValueError, "尚未核实集成"):
            self.call("finish", p)

    def test_V24_returned_proposal_resurfaces_sources(self):
        result = self.publish()
        ledger = read_state(self.cfg)[1]["care"]
        source = ledger["proposals"][result["run"]]["sources"][0]
        with self.assertRaises(ValueError):
            self.call("reconcile", {"return": result["run"], "reason": "发布被退回"})
        self.call(
            "reconcile",
            {
                "return": result["run"],
                "reason": "发布被退回",
                "proof": "演练中未合入",
                "confirmed_absent": True,
            },
        )
        self.assertIn(source, self.call("scan")["sources"])

    def test_V25_update_replacement_and_retirement(self):
        self.activate()

        def revise(text, action, item):
            write("orders.py", text + "\n")
            source = commit()
            scan = self.scanned()
            self.assertEqual(
                set(scan["decisions"]),
                {
                    source,
                    "card:invoice" if item.get("replaces") else "card:" + item["id"],
                },
            )
            for k in scan["decisions"]:
                scan["decisions"][k] = decide(action, item)
            prepared = self.call("finish", scan)
            proposal = self.call("publish", prepared["template"])
            git("merge", "--ff-only", proposal["branch"])
            self.assertTrue(self.call("reconcile")["landed"])
            self.advance()

        revise("new = 1", "update", card(title="订单查询"))
        self.assertEqual(
            self.call("search", key="订单")["hits"][0]["title"], "订单查询"
        )
        revise(
            "new = 2", "create", card("better", title="对照条款", replaces="invoice")
        )
        self.assertEqual(
            self.call("search", {"history": True}, key="订单查询")["hits"][0]["status"],
            "superseded",
        )
        revise("new = 3", "retire", {"id": "better"})
        self.assertFalse(self.call("search", key="对照条款")["hits"])
        self.assertEqual(
            self.call("search", {"history": True}, key="对照条款")["hits"][0]["status"],
            "retired",
        )

    def test_root_file_links_survive_changes_and_deletion(self):
        links = ["README.md", "inbox.py", "LICENSE"]
        write("inbox.py", "pass\n")
        write("LICENSE", "example\n")
        commit()
        prepared = self.proposal(card(links=links))
        proposal = self.call("publish", prepared["template"])
        git("merge", "--ff-only", proposal["branch"])
        self.assertTrue(self.call("reconcile")["landed"])
        self.advance()
        path = ".aidev/knowledge/cards/invoice.md"
        graph = self.call("graph", key="invoice")["graph"]
        for name in links:
            self.assertIn(path, graph[name]["incoming"])
        self.assertTrue(self.call("search", key="票据")["hits"])

        write("README.md", "updated\n")
        Path("inbox.py").unlink()
        Path("LICENSE").unlink()
        commit()
        reasons = self.call("audit")["due_cards"]["card:invoice"]["reasons"]
        self.assertCountEqual(reasons, ["changed:" + name for name in links])
        self.assertFalse(self.call("search", key="票据")["hits"])
        history = self.call("graph", {"history": True}, key="invoice")["graph"]
        self.assertEqual(history[path]["status"], "review")
        plan = self.scanned()
        for key in plan["decisions"]:
            plan["decisions"][key] = decide("update", card(links=["LICENSE"]))
        with self.assertRaisesRegex(ValueError, "关联文件不存在"):
            self.call("finish", plan)
        for key in plan["decisions"]:
            plan["decisions"][key] = decide("update", card(links=["README.md"]))
        prepared = self.call("finish", plan)
        proposal = self.call("publish", prepared["template"])
        git("merge", "--ff-only", proposal["branch"])
        self.assertTrue(self.call("reconcile")["landed"])
        self.assertTrue(self.call("search", key="票据")["hits"])

    def check_batches(self, trigger):
        policy = json.loads(care.POLICY.read_text(encoding="utf-8"))
        policy["batch_size"] = 2
        write(care.POLICY, json.dumps(policy))
        ids = [self.base]
        for n in range(4):
            write("test.txt", str(n))
            ids.append(commit())
        opts = self.background() if trigger == "native" else {}
        if trigger == "event":
            opts = {"trigger": "event", "event": "merged-1"}
        processed = []
        for i in range(3):
            p = self.scanned(**opts)
            processed.extend(p["decisions"])
            result = self.call("finish", p)
            self.assertEqual(result["more"], i < 2)
            if i < 2:
                status = self.call("status")
                self.assertIsNone(status["cursor"])
                self.assertIsNone(status["last_success"])
                self.assertIsNone(status["last_background"])
        self.assertCountEqual(ids, processed)
        self.assertEqual(self.call("status")["cursor"], ids[-1])
        if trigger == "native":
            self.assertEqual(self.call("status")["scheduling"], "run-recorded")
        if opts:
            before = git("rev-parse", "aidev-meta")
            duplicate = self.call("scan", opts)
            self.assertEqual(duplicate["status"], "duplicate")
            self.assertEqual(duplicate["run"], result["run"])
            self.assertEqual(git("rev-parse", "aidev-meta"), before)
        self.assertEqual(self.call("scan")["status"], "already-covered")

    def test_V22_batches_no_skip(self):
        self.check_batches("foreground")

    def test_native_batches_share_event(self):
        self.check_batches("native")

    def test_merge_batches_share_event(self):
        self.check_batches("event")

    def test_V24_two_clones_reuse_unmerged_publication(self):
        from common import refresh

        server = Path.cwd().parent / "fixture.git"
        git("init", "--bare", "-qb", "main", str(server))
        git("remote", "add", "origin", str(server))
        git("push", "-q", "origin", "main")
        self.cfg["coord_remote"] = "origin"
        refresh(self.cfg)
        self.advance()
        write("ticket.py", "owner = 'A'\n")
        source = commit()
        git("push", "-q", "origin", "main")
        read = self.scanned()
        read["decisions"][source] = decide("create", card())
        prepared = self.call("finish", read)
        out = self.call("publish", prepared["template"])
        self.assertEqual(
            git("ls-remote", "origin", "refs/heads/" + out["branch"]).split()[0],
            out["commit"],
        )
        fresh = server.parent / "fresh"
        git("clone", "--no-local", "-q", str(server), str(fresh))
        os.chdir(fresh)
        refresh(self.cfg)
        before = git("rev-parse", "aidev-meta")
        self.assertEqual(self.call("scan")["pending"], [out["run"]])
        self.assertEqual(git("rev-parse", "aidev-meta"), before)
        self.assertEqual(
            self.call("status")["pending"][out["run"]]["commit"], out["commit"]
        )
        git("merge", "--ff-only", "origin/" + out["branch"])
        git("push", "-q", "origin", "main")
        self.assertEqual(self.call("reconcile")["landed"], [out["run"]])
        self.assertEqual(
            self.call("search", key="票据")["hits"][0]["status"], "current"
        )

    def test_V20_replay_does_not_recredit_on_later_target_or_window(self):
        native = self.background()
        self.call("finish", self.scanned(**native))
        write("later.py", "pass\n")
        later = commit()
        self.time += dt.timedelta(days=7)
        last = git("rev-parse", "aidev-meta")
        self.assertEqual(self.call("scan", native).get("status"), "duplicate")
        self.assertEqual(git("rev-parse", "aidev-meta"), last)
        self.assertEqual(self.call("status")["scheduling"], "overdue")
        self.assertIn(later, self.call("audit")["sources"])

    def test_V20_failure_receipt_idempotent(self):
        native = self.background()
        data = {**native, "reason": "无仓库权限"}
        self.call("fail", data)
        last = git("rev-parse", "aidev-meta")
        self.assertEqual(self.call("fail", data)["status"], "duplicate")
        self.assertEqual(git("rev-parse", "aidev-meta"), last)
        self.assertEqual(self.call("scan", native)["status"], "duplicate")
        self.assertEqual(self.call("status")["scheduling"], "background-failed")

    def test_V21_crossing_window_does_not_cover_next_run(self):
        # Weekly Monday 09:00 (01:00 UTC).
        self.time = dt.datetime(2026, 7, 13, 0, 58, tzinfo=dt.timezone.utc)
        native = self.background()
        params = self.scanned(**native)
        self.time += dt.timedelta(minutes=3)
        self.call("finish", params)
        self.assertTrue(self.call("status")["due"])
        self.assertEqual(self.call("status")["scheduling"], "overdue")

    def test_V22_unverified_closure_and_placeholder_not_exempt(self):
        write(".aidev/changes/20260710-票据/closed.json", "{}")
        oid = commit()
        params = self.scanned()
        with self.assertRaisesRegex(ValueError, "未核实"):
            self.call("finish", params)
        params["decisions"][oid] = decide("defer")
        params["decisions"][self.base]["reason"] = "TODO"
        with self.assertRaisesRegex(ValueError, "处置理由"):
            self.call("finish", params)

    def test_V24_expired_proposal_cannot_be_confirmed(self):
        proposal = self.publish()
        git("merge", "--ff-only", proposal["branch"])
        self.time = self.time.replace(year=2032)
        status = self.call("reconcile")
        self.assertEqual(status["landed"], [])
        self.assertIn(proposal["run"], status["pending"])
        self.assertFalse(self.call("search", key="票据")["hits"])
        self.assertIn("card:invoice", self.call("audit")["due_cards"])

    def test_V25_feedback_after_scan_invalidates_coverage(self):
        prop = self.activate()
        write("misc.py", "x = 1")
        commit()
        params = self.scanned()
        old, m = read_state(self.cfg)
        m["issues"]["review"] = {
            "source": prop["report"],
            "blocking": True,
            "state": "open",
        }
        commit_state(self.cfg, old, m, "observer", "feedback")
        self.assertFalse(self.call("search", key="票据")["hits"])
        with self.assertRaisesRegex(ValueError, "变化"):
            self.call("finish", params)

    def test_V25_unmanaged_drafts_and_history_provenance(self):
        self.activate()
        write(".aidev/knowledge/legacy.md", "# 退回草稿\n旧主张")
        commit()
        self.assertFalse(self.call("search", key="旧主张")["hits"])
        old = self.call("search", {"history": True}, key="旧主张")["hits"][0]
        self.assertEqual(old["status"], "historical")
        self.time = self.time.replace(year=2032)
        hit = self.call("search", {"history": True}, key="票据")["hits"][0]
        self.assertIn("due", hit["reasons"])
        self.assertIn(hit["as_of"], hit["sources"])

    def test_V26_mode_only_source_change_triggers_review(self):
        self.activate()
        git("update-index", "--chmod=+x", "orders.py")
        git("commit", "-qm", "executable")
        self.assertFalse(self.call("search", key="票据")["hits"])
        self.assertIn("card:invoice", self.call("audit")["due_cards"])

    def test_V26_rewrite_between_batches_is_gap(self):
        policy = json.loads(care.POLICY.read_text(encoding="utf-8"))
        policy["batch_size"] = 1
        write(care.POLICY, json.dumps(policy))
        write("later.py", "1")
        commit()
        self.assertTrue(self.advance()["more"])
        git("switch", "-qc", "other", self.base)
        git("branch", "-f", "main", self.base)
        self.assertEqual(self.call("scan").get("status"), "incomplete")

    def test_V21_disabled_epoch_cannot_be_reclaimed_or_repeated(self):
        native = self.background()
        self.call("finish", self.scanned(**native))
        alias = {**native, "event": "different-id-same-window"}
        repeat = self.call("scan", alias)
        self.assertEqual(repeat["status"], "already-covered")
        self.assertEqual(len(read_state(self.cfg)[1]["care"]["runs"]), 1)
        before = git("rev-parse", "aidev-meta")
        self.time += dt.timedelta(days=7)
        self.assertEqual(self.call("scan", alias)["status"], "duplicate")
        self.assertEqual(self.call("status")["scheduling"], "overdue")
        self.assertEqual(before, git("rev-parse", "aidev-meta"))
        self.call(
            "register",
            {
                "job": self.call("schedule")["job"],
                "mode": "disabled",
                "handover": "主端已停",
                "proof": "已回读禁用状态",
                "epoch": native["epoch"],
            },
        )
        with self.assertRaisesRegex(ValueError, "版本已变"):
            self.background(epoch=native["epoch"])
        self.assertEqual(
            self.call("status")["registrations"][0]["native_id"], native["native_id"]
        )

    def test_V22_unknown_code_below_report_directory_is_not_derived(self):
        self.advance()
        write(".aidev/reports/maintenance/log/render.py", "return_value = 3")
        write(".aidev/reports/maintenance/log/v1.md", "# log")
        oid = commit()
        self.assertEqual(
            self.call("audit")["sources"][oid]["paths"],
            [".aidev/reports/maintenance/log/render.py"],
        )

    def test_V23_due_can_notify_again_then_clear_when_source_restored(self):
        self.activate()
        write("orders.py", "changed")
        commit()
        reminders = []
        for i in range(2):
            params = self.scanned()
            params["decisions"]["card:invoice"] = {
                "action": "defer",
                "reason": "等待复测",
                "until": f"2026-07-{8 + i:02d}",
            }
            reminders.append(self.call("finish", params)["report"])
            self.time += dt.timedelta(days=1)
        self.assertNotEqual(*reminders)
        write("orders.py", "def order(): return 12\n")
        commit()
        params = self.scanned()
        self.assertIn("card:invoice", params["decisions"])
        self.assertTrue(self.call("finish", params)["effective"])
        self.assertEqual(self.call("scan")["status"], "already-covered")

    def test_V24_card_expired_before_publication_must_not_create_branch(self):
        prepared = self.proposal(card(review_on="2026-07-08"))
        self.time += dt.timedelta(days=1)
        retry = self.call("scan", {"takeover": prepared["run"]}, actor="B")
        with self.assertRaisesRegex(ValueError, "复查日"):
            self.call("publish", retry["template"], actor="B")
        self.assertFalse(git("branch", "--list", prepared["branch"]))
        self.call(
            "fail",
            {
                **retry["template"],
                "publish_not_started": True,
                "reason": "卡片复查日期已到",
            },
            actor="B",
        )

    def test_V24_stale_landing_reopened_and_corrected(self):
        prop = self.publish()
        write("orders.py", "def order(): return 15\n")
        commit()
        git("merge", "--no-edit", prop["branch"])
        status = self.call("reconcile")
        self.assertFalse(status["landed"])
        self.assertEqual(status["pending"][prop["run"]]["state"], "review")
        params = self.scanned()
        self.assertIn("card:invoice", params["decisions"])
        params["decisions"]["card:invoice"] = decide(
            "update", card(body="按最新条件核实")
        )
        fix = self.call("finish", params)
        result = self.call("publish", fix["template"])
        git("merge", "--ff-only", result["branch"])
        second = self.call("reconcile")
        self.assertEqual(second["landed"], [result["run"]])
        self.assertFalse(second["pending"])
        self.assertTrue(self.advance()["effective"])
        self.assertTrue(self.call("search", key="最新条件")["hits"])

    def test_V24_stale_writer_cannot_publish_after_takeover(self):
        prepared = self.proposal()
        stale = read_state(self.cfg)[1]
        self.time += dt.timedelta(minutes=15)
        takeover = self.call("scan", {"takeover": prepared["run"]}, actor="B")
        self.time -= dt.timedelta(minutes=15)
        with self.assertRaisesRegex(ValueError, "旧端"):
            care.dispatch(
                self.cfg, stale, "care-publish", None, prepared["template"], "desk"
            )
        self.assertFalse(git("branch", "--list", prepared["branch"]))
        self.time += dt.timedelta(minutes=15)
        self.call("publish", takeover["template"], actor="B")

    def test_V26_replacement_preserves_original_commit_links(self):
        self.activate()
        write("other.py", "other=1")
        oid = commit()
        params = self.scanned()
        params["decisions"][oid] = decide("create", card("better", replaces="invoice"))
        prepared = self.call("finish", params)
        proposal = self.call("publish", prepared["template"])
        git("merge", "--ff-only", proposal["branch"])
        self.assertTrue(self.call("reconcile")["landed"])
        self.assertTrue(self.call("search", key="票据")["hits"])
        Path("orders.py").unlink()
        commit()
        self.assertIn(
            "changed:orders.py",
            self.call("audit")["due_cards"]["card:better"]["reasons"],
        )

    def test_V26_shallow_clone_does_not_reuse_covered_cursor(self):
        self.activate()
        source = Path.cwd().as_uri()
        shallow = Path.cwd().parent / "partial"
        git("clone", "-q", "--depth=1", source, str(shallow))
        os.chdir(shallow)
        git("fetch", "-q", "origin", "aidev-meta:aidev-meta")
        self.assertEqual(self.call("status")["cursor"], git("rev-parse", "HEAD"))
        self.assertEqual(self.call("scan")["status"], "incomplete")
        self.assertFalse(self.call("search", key="票据")["hits"])
        self.assertIn(
            "history-gap",
            self.call("search", {"history": True}, key="票据")["hits"][0]["reasons"],
        )
