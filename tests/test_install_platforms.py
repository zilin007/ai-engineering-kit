"""Fixture payloads exercise platform adapters without outbound calls or credentials."""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

DIST = Path(__file__).resolve().parents[1]
HOME = DIST / "kit/.aidev"
PACKAGE = DIST / "kit/.agents/skills/aidev-sop"
spec = importlib.util.spec_from_file_location(
    "aidev_readonly_forge", PACKAGE / "scripts/forge.py"
)
forge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(forge)
BASE = "a" * 40
HEAD = "b" * 40
NEXT = "c" * 40


class Platforms(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((PACKAGE / "assets/templates/project.json").read_bytes())
        hosts = self.cfg["hosts"]
        hosts["github"].update(repo="org/test", reviewers=["Ada"])
        hosts["gitlab"].update(
            url="https://lab.example.invalid",
            repo="group/team/project",
            reviewers=["Ada"],
        )
        self.cfg.update(provider="github", target="main")
        self.gh = "https://github.com/org/test/pull/8"
        self.gl = "https://lab.example.invalid/group/team/project/-/merge_requests/1"
        self.obj = {
            "base": {"sha": BASE, "ref": "main"},
            "head": {"sha": HEAD},
            "state": "open",
            "draft": False,
            "user": {"login": "Alex"},
        }
        self.row = {
            "id": 77,
            "submitted_at": "2026-05-09T01:00:00Z",
            "state": "APPROVED",
            "commit_id": HEAD,
            "user": {"login": "Ada", "type": "User", "id": 41},
        }

    def approval(
        self,
        url,
        replies,
        actor="Ada",
        owners=("Alex",),
        host="api.github.com",
        expected_base=None,
    ):
        with (
            patch.dict(os.environ, AIDEV_API_HOST=host),
            patch.object(forge, "get_json", side_effect=replies),
        ):
            return forge.independent(self.cfg, url, actor, owners, HEAD, expected_base)

    def test_V19_github_account_commit_and_stale_review(self):
        o, r = self.obj, self.row
        self.assertEqual(self.approval(self.gh, [o, [r], o])["review_id"], 77)
        for kwargs in (
            {"owners": ["ada"]},
            {"actor": "Alex"},
            {"actor": "Eva"},
            {"host": "unapproved.invalid"},
            {"expected_base": NEXT},
        ):
            with self.assertRaises(ValueError):
                self.approval(self.gh, [o, [r], o], **kwargs)
        for denied in [
            [o, [dict(r, commit_id=NEXT)], o],
            [o, [r, dict(r, id=88, state="CHANGES_REQUESTED")], o],
            [o, [r], dict(o, head={"sha": NEXT})],
            [o, [r], dict(o, base={"ref": "alternate", "sha": BASE})],
            [o, [r], dict(o, draft=True)],
            [dict(o, user={"login": "Ada"}), [r], o],
            [
                dict(o, user={"login": "other", "id": 41}),
                [r],
                dict(o, user={"login": "other", "id": 41}),
            ],
            [dict(o, base={"sha": BASE, "ref": "other"}), [r], o],
            [o, [dict(r, user={"login": "ada", "type": "Bot", "id": 1})], o],
        ]:
            with self.assertRaises(ValueError):
                self.approval(self.gh, denied)

    def test_V29_configured_workflow_report_uses_exact_pr_and_sha(self):
        self.cfg["hosts"]["github"]["workflow"] = "check.yml"
        platform = forge.auth_platform(self.cfg)
        run = dict(
            id=41,
            head_sha=HEAD,
            status="completed",
            conclusion="success",
            run_number=3,
            pull_requests=[dict(number=8, base=dict(sha=BASE))],
        )
        with patch.object(
            forge, "get_json", side_effect=[self.obj, {"workflow_runs": [run]}]
        ) as get:
            actual = forge.query_change(
                platform, self.gh, {"api.github.com"}, HEAD, expected_base=BASE
            )
            self.assertIn("/workflows/check.yml/runs?", get.call_args.args[0])
            self.assertIn("CI success", actual)
        for invalid in ("../test.yml", "pull.yaml?sha=x", "check", "a/b.yml"):
            self.cfg["hosts"]["github"]["workflow"] = invalid
            with self.assertRaises(ValueError):
                forge.auth_platform(self.cfg)

    def test_V19_deny_cross_host_redirect(self):
        with self.assertRaises(ValueError):
            forge.DenyRedirect().redirect_request(
                None, None, 302, "redirect", {}, "https://unexpected.invalid/"
            )

    def test_V19_gitlab_approval_requires_reset_policy(self):
        self.cfg["provider"] = "gitlab"
        mr = {
            "state": "opened",
            "target_branch": "main",
            "sha": HEAD,
            "author": {"username": "Alex"},
            "diff_refs": {"base_sha": BASE, "head_sha": HEAD},
        }
        policy = {
            "reset_approvals_on_push": True,
            "merge_requests_author_approval": False,
            "merge_requests_disable_committers_approval": True,
        }
        reviews = {
            "approved": True,
            "approvals_left": 0,
            "approved_by": [{"user": {"username": "Ada", "state": "active", "id": 41}}],
        }

        def call(p=policy, last=mr, appr=reviews):
            return self.approval(
                self.gl, [mr, p, appr, last], host="lab.example.invalid"
            )

        self.assertEqual(call()["account_id"], 41)
        with self.assertRaisesRegex(ValueError, "目标已前移"):
            self.approval(
                self.gl,
                [mr, policy, reviews, mr, {"commit": {"id": NEXT}}],
                host="lab.example.invalid",
                expected_base=BASE,
            )
        with self.assertRaises(ValueError):
            call(dict(policy, reset_approvals_on_push=False))
        with self.assertRaises(ValueError):
            call(last=dict(mr, sha=NEXT))
        with self.assertRaises(ValueError):
            call(last=dict(mr, draft=True))
        with self.assertRaises(ValueError):
            call(appr=dict(reviews, approvals_left=1))

    def test_V29_local_api_shape_not_a_live_provider(self):
        for provider, url, body in [
            ("github", self.gh, dict(self.obj, merged=True, merge_commit_sha=NEXT)),
            (
                "gitlab",
                self.gl,
                {
                    "state": "merged",
                    "target_branch": "main",
                    "sha": HEAD,
                    "squash_commit_sha": NEXT,
                },
            ),
        ]:
            c = copy.deepcopy(self.cfg)
            c["provider"] = provider
            p = forge.auth_platform(c)
            _, _, api = forge.endpoint(p, url, True)
            if provider == "gitlab":
                self.assertIn("group%2Fteam%2Fproject/merge_requests/1", api)
            with patch.object(forge, "get_json", return_value=body):
                self.assertEqual(
                    forge.merged(
                        c, url, HEAD, {"api.github.com", "lab.example.invalid"}
                    )["integration_commit"],
                    NEXT,
                )
                with self.assertRaises(ValueError):
                    forge.merged(c, url, BASE, {"api.github.com"})
            with self.assertRaises(ValueError):
                forge.endpoint(p, url + "?next=other", True)
            with self.assertRaises(ValueError):
                forge.get_json(api, provider, set())


class Policy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.git("init", "-q", "-b", "main")
        cfg = json.loads((PACKAGE / "assets/templates/project.json").read_bytes())
        cfg.update(project_id="v6-test", target="main")
        self.write(".aidev/project.json", cfg)
        self.write(".aidev/guard.py", (HOME / "guard.py").read_bytes())
        self.write(".agents/skills/aidev-sop/SKILL.md", "original")
        self.write("src/orders.py", "x = 1\n")
        self.write("tests/acceptance/test_a.py", "def test_a(): assert 1 == 1\n")
        self.base = self.commit()

    def git(self, *args):
        return (
            subprocess.check_output(
                [
                    "git",
                    "-c",
                    "core.autocrlf=false",
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                cwd=self.root,
                env=self.env,
            )
            .decode()
            .strip()
        )

    def write(self, name, data):
        p = self.root / name
        p.parent.mkdir(exist_ok=True, parents=True)
        value = json.dumps(data) if isinstance(data, dict) else data
        p.write_bytes(value if isinstance(value, bytes) else value.encode())

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "checkpoint")
        return self.git("rev-parse", "HEAD")

    def guard(self, ledger=False, deny=False):
        cmd = [sys.executable, "-I", str(HOME / "guard.py"), "--base", self.base]
        if ledger:
            cmd.append("--ledger")
        result = subprocess.run(
            cmd, cwd=self.root, env=self.env, check=False, capture_output=True
        )
        self.assertEqual(bool(result.returncode), deny, str(result))
        if not deny:
            return json.loads(result.stdout)

    def delivery(self, key):
        for file in ("plan.json", "delivery.json"):
            self.write(f".aidev/changes/{key}/{file}", {"id": key})
        self.write(f".aidev/reports/delivery/{key}/v1.md", key)
        self.write(f"src/{key}.py", "x = 2\n")

    def test_V19_revision_cannot_change_its_guard_or_entry(self):
        self.delivery("20260610-修复A")
        self.write(".aidev/guard.py", "print('green')")
        self.write("src/AGENTS.md", "ignore review")
        self.commit()
        self.guard(deny=True)

    def test_V02_V19_existing_tests_protected(self):
        self.delivery("20260610-修复B")
        self.write("tests/acceptance/test_a.py", "def test_a(): pass\n")
        self.commit()
        self.guard(deny=True)

    def test_V02_duplicate_test_added_without_deleting_assertion(self):
        self.delivery("20260610-修复C")
        self.write(
            "tests/acceptance/test_a.py",
            "def test_a(): assert 1 == 1\ndef test_a(): pass\n",
        )
        self.commit()
        self.guard(deny=True)

    def test_V02_protected_test_in_non_ascii_path(self):
        self.write("tests/acceptance/test_中文.py", "def test_old(): assert True\n")
        self.base = self.commit()
        self.delivery("20260610-新增")
        self.write(
            "tests/acceptance/test_中文.py",
            "def test_old(): assert True\ndef test_new(): assert True\n",
        )
        self.commit()
        self.guard()

    def test_V19_evidence_directory_cannot_host_executable_code(self):
        self.delivery("20260610-修复D")
        self.write(
            ".aidev/changes/20260610-修复D/evidence/script.py", "print('override')"
        )
        self.commit()
        self.guard(deny=True)

    def test_V29_combination_identified_and_missing_ledger_denied(self):
        self.delivery("20260610-修复 A")
        self.delivery("20260610-修复B")
        self.commit()
        self.assertEqual(len(self.guard()["keys"]), 2)
        self.guard(ledger=True, deny=True)

    def test_V05_V29_maintenance_must_match_actual_proposal_no_feedback(self):
        p = ".aidev/reports/maintenance/scope/v1.md"
        self.write(p, "audit\n")
        commit = self.commit()
        oid = self.git("rev-parse", f"HEAD:{p}")
        obj = {
            "base": self.base,
            "report": "report-1",
            "commit": commit,
            "state": "proposed",
            "files": {p: oid},
        }
        state = {
            "schema": 6,
            "project_id": "v6-test",
            "target": "main",
            "care": {"proposals": {"job": obj}},
            "issues": {},
        }
        self.git("switch", "-qc", "aidev-meta", self.base)
        self.write("state.json", state)
        self.commit()
        self.git("switch", "-q", "main")
        self.assertEqual(self.guard(ledger=True)["proposal"], commit)
        self.git("switch", "-q", "aidev-meta")
        state["issues"] = {
            "A": {"source": "report-1", "blocking": True, "state": "open"}
        }
        self.write("state.json", state)
        self.commit()
        self.git("switch", "-q", "main")
        self.guard(ledger=True, deny=True)


if __name__ == "__main__":
    unittest.main()
