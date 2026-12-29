"""Exercise actual project CLI, branch ledger, late feedback and target verification."""

import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RELEASE = Path(__file__).resolve().parents[1]


class CareClient(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="S11 资料复验 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "内部 项目"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_TERMINAL_PROMPT="0",
            GIT_ALLOW_PROTOCOL="file",
            GIT_AUTHOR_NAME="Care Fixture",
            GIT_COMMITTER_NAME="Care Fixture",
            GIT_AUTHOR_EMAIL="audit@example.invalid",
            GIT_COMMITTER_EMAIL="audit@example.invalid",
            PYTHONDONTWRITEBYTECODE="1",
        )
        subprocess.run(
            [sys.executable, "-B", str(RELEASE / "install.py"), str(self.root)],
            env=self.env,
            capture_output=True,
            timeout=40,
            check=True,
        )
        self.git("config", "core.autocrlf", "false")
        cfg = self.root / ".aidev/project.json"
        c = json.loads(cfg.read_text(encoding="utf-8"))
        c.update(
            modules={"tickets": ["ticket.py", "tests/*"]},
            checks={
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
        )
        cfg.write_bytes(json.dumps(c).encode())
        (self.root / "tests").mkdir()
        (self.root / "ticket.py").write_bytes(b"def owner(a,b):return a==b\n")
        (self.root / "tests/test_ticket.py").write_bytes(
            b"import unittest\nfrom ticket import owner\nclass Ticket(unittest.TestCase):\n    def test_owner(self):self.assertTrue(owner('A','A'))\n"
        )
        for f in ("product.md", "architecture/current.md", "architecture/modules.md"):
            (self.root / ".aidev" / f).write_text(
                "tickets 负责按身份判断票据所有权，调用者传入身份。", encoding="utf-8"
            )
        self.commit()
        self.flow("baseline")
        self.commit()

    def git(self, *args):
        return (
            subprocess.check_output(
                ["git", *args], cwd=self.root, env=self.env, timeout=35
            )
            .decode("utf-8")
            .strip()
        )

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "care fixture")
        return self.git("rev-parse", "HEAD")

    def flow(self, action, data=None, *args, ok=True):
        res = subprocess.run(
            [
                sys.executable,
                "-B",
                ".aidev/flow.py",
                action,
                *args,
                "--actor",
                "desk-A",
                "--input",
                "-",
            ],
            input=json.dumps(data or {}).encode(),
            capture_output=True,
            cwd=self.root,
            env=self.env,
            timeout=60,
            check=False,
        )
        self.assertEqual(
            res.returncode,
            0 if ok else 1,
            msg=f"{action} {res.stdout.decode()} {res.stderr.decode()}",
        )
        answer = json.loads(res.stdout)
        self.assertEqual(answer["ok"], ok)
        return answer

    def test_V05_V14_V22_V24_V27_maintenance_through_client(self):
        spec = self.flow("care-schedule")
        self.flow(
            "care-register",
            {
                "job": spec["job"],
                "mode": "foreground",
                "proof": "offline fixture, no native schedule",
            },
        )
        self.assertEqual(self.flow("status")["maintenance"]["action"], "care-scan")
        (self.root / "ticket.py").write_bytes(b"def owner(a,b):\n    return a == b\n")
        base = self.commit()
        event = {"trigger": "event", "event": "authorized-sample"}
        scan = self.flow("care-scan", event)
        params = scan["template"]
        for oid in params["decisions"]:
            params["decisions"][oid] = {
                "action": "none",
                "reason": "初次接入与授权基线，不产生单独经验",
            }
        params["decisions"][base] = {
            "action": "create",
            "reason": "票据读取大小写受影响",
            "card": {
                "id": "ownership",
                "title": "票据身份校验",
                "body": "身份比较保持一致",
                "module": "tickets",
                "applies": "认证身份",
                "counterexample": "提前转小写会让 A 与 a 相等",
                "verify": "比较 A 与 a",
                "review_on": (
                    datetime.date.today() + datetime.timedelta(days=90)
                ).isoformat(),
                "links": [],
                "replaces": "",
            },
        }
        params.update(audit="已查看主线与用例", result="新增一条票据来源候选")
        self.flow("care-finish", {**params, "decisions": {}}, ok=False)
        ready = self.flow("care-finish", params)
        self.assertEqual(self.flow("status")["maintenance"]["action"], "care-publish")
        proposal = self.flow("care-publish", ready["template"])
        rid = proposal["report"]
        self.assertEqual(self.git("rev-parse", "main"), base)
        self.assertEqual(self.git("status", "--porcelain"), "")
        rev = self.git("rev-parse", "aidev-meta")
        self.assertEqual(self.flow("care-scan", event)["status"], "duplicate")
        self.assertEqual(self.git("rev-parse", "aidev-meta"), rev)
        self.assertIn("票据", self.flow("report", {"rid": rid})["report"]["body"])
        card_path = ".aidev/knowledge/cards/ownership.md"
        self.assertNotIn(
            card_path,
            [
                row["path"]
                for row in self.flow("care-search", {"query": "票据身份校验"})["hits"]
            ],
        )
        self.git("switch", "-q", proposal["branch"])
        self.flow("ci", {}, "--base", base)
        issues = [
            self.flow(
                "feedback",
                {
                    "rid": rid,
                    "source": f"observer {n}",
                    "text": f"检查条款 {n}",
                    "blocking": True,
                },
            )["issue"]["id"]
            for n in (1, 2)
        ]
        self.flow(
            "receipt", {"rid": rid, "reader": "reviewer", "proof": "local test receipt"}
        )
        self.flow("ci", {}, "--base", base, ok=False)
        for idx, issue in enumerate(issues):
            self.flow(
                "resolve-comment",
                {"id": issue, "fix": "明确核查假设", "proof": "复核输入大小写和调用方"},
            )
            self.flow("ci", {}, "--base", base, ok=idx == 1)
        self.git("switch", "-q", "main")
        self.git("merge", "--ff-only", proposal["branch"])
        self.assertEqual(self.flow("status")["maintenance"]["action"], "care-reconcile")
        self.assertEqual(self.flow("care-reconcile")["landed"], [proposal["run"]])
        audit = self.flow("audit", {"files": True})
        self.assertTrue(audit["ready"], audit)
        self.assertIn(card_path, audit["governance"]["files"])
        self.assertEqual(
            self.flow("care-search", {"query": "票据身份校验"})["hits"][0]["path"],
            card_path,
        )
        self.assertEqual(
            self.flow("care-search", {"query": "票据身份校验"})["hits"][0]["status"],
            "current",
        )
        self.assertEqual(self.git("status", "--porcelain"), "")
