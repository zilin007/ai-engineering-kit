"""Real file-protocol remote and separate clone processes, including interrupted publication."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "kit/.agents/skills/aidev-sop/scripts"

# Each invocation uses a separate Python process. Faults terminate the process, not the git server.
WORKER = """
import json,sys,os
sys.path.insert(0,sys.argv[1])
import common as g, reports
mode,actor=sys.argv[2:]
c=dict(project_id='offline-quality',target='main',coord_remote='origin')
def log(data):
    print(json.dumps(data,ensure_ascii=True),flush=True)
if mode=='snapshot':
    log({'snapshot':g.snapshot()})
    sys.exit(0)
if mode=='foreign':
    c['project_id']='unrelated-fork'
if mode=='lock':
    with g.mutex():
        log({'locked':True})
        input()
    sys.exit(0)
if mode=='interrupt-replace':
    os.replace=lambda *a:os._exit(97)
    g.save('票据 工程.txt','incomplete new state')
    sys.exit('did not interrupt')
try:
    g.refresh(c)
    prev,st=g.read_state(c)
    if mode=='inspect' or mode=='foreign':
        log({'oid':prev,'state':st})
        sys.exit(0)
    if mode=='contend':
        log({'ready':prev})
        input()
    if mode.startswith('cut-') or mode=='no-readback':
        real=g.process
        def interrupted(*args,**opts):
            if args[0]=='push' and mode=='cut-before':
                os._exit(97)
            if args[0]=='ls-remote' and mode=='no-readback':
                from subprocess import CompletedProcess
                return CompletedProcess(args,1,stdout=b'')
            result=real(*args,**opts)
            if args[0]=='push' and not result.returncode and mode=='cut-after':
                os._exit(97)
            return result
        g.process=interrupted
    if mode.startswith('channel-'):
        from pathlib import Path
        inbox=Path.cwd().parent/'fake-channel'
        channel=dict(rid='test/v1',channel='offline')
        result=reports.action(st,'send-intent',channel,actor)
        key=result['operation']['key']
        if result['send']:
            prev=g.commit_state(c,prev,st,actor,'intent')
            if mode=='channel-intent':os._exit(97)
        if not inbox.exists():
            if not result['send']:
                retry=reports.action(st,'send-result',dict(channel,key=key,state='not-sent',proof='verified absent once',verified_absent=True),actor)
                assert retry['send']
                prev=g.commit_state(c,prev,st,actor,'verified-absent')
            with inbox.open('x') as sink:
                sink.write(key)
            if mode=='channel-success':os._exit(97)
        assert inbox.read_text()==key
        if mode=='channel-read':os._exit(97)
        result=reports.action(st,'send-result',dict(channel,key=key,state='confirmed',proof=inbox.read_text()),actor)
        g.commit_state(c,prev,st,actor,'received')
        if mode=='channel-written':os._exit(97)
        log(result)
        sys.exit(0)
    if mode=='setup':
        st['reports']['test/v1']=dict(version=1,kind='delivery',summary='test only',work=None,at=g.now())
    elif mode=='receipt':
        reports.action(st,'receipt',dict(rid='test/v1',reader='reader',proof='fixture proof'),actor)
        st['schedule']={'owner':actor}
    elif mode in ('send','cut-after','cut-before','no-readback'):
        result=reports.action(st,'send-intent',dict(rid='test/v1',channel='offline'),actor)
        if not result['send']:
            log(result)
            sys.exit(0)
    elif mode=='confirm':
        key=next(iter(st['effects']))
        reports.action(st,'send-result',dict(rid='test/v1',channel='offline',state='confirmed',key=key,proof='synthetic channel receipt'),actor)
    else:
        st['work']['ticket']={'holder':actor,'epoch':st['rev']+1}
    rev=g.commit_state(c,prev,st,actor,mode)
    log({'oid':rev,'prior':prev,'state':st})
except (ValueError,RuntimeError,OSError) as e:
    log({'error':str(e)})
    sys.exit(3)
"""


class Coordination(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="v6 CAS 中文 ")
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_ALLOW_PROTOCOL="file",
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="core.autocrlf",
            GIT_CONFIG_VALUE_0="false",
            GIT_AUTHOR_NAME="Fixture",
            GIT_COMMITTER_NAME="Fixture",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_EMAIL="test@example.invalid",
            GIT_TERMINAL_PROMPT="0",
        )
        self.server = self.root / "origin.git"
        self.seed = self.root / "seed"
        self.git(self.root, "init", "-q", "--bare", "-b", "main", str(self.server))
        for k in ("receive.denyNonFastForwards", "receive.denyDeletes"):
            self.git(self.server, "config", k, "true")
        self.git(self.root, "init", "-q", "-b", "main", str(self.seed))
        self.file = "票据 工程.txt"
        self.body = "留在当前目录，不得修改。\n".encode()
        (self.seed / self.file).write_bytes(self.body)
        self.git(self.seed, "add", "-A")
        self.git(self.seed, "commit", "-qm", "business")
        self.git(self.seed, "remote", "add", "origin", str(self.server))
        self.git(self.seed, "push", "-qu", "origin", "main")
        self.rev = self.call(self.seed, "setup")["oid"]
        self.other = self.clone("新客户端")

    def git(self, cwd, *args):
        return (
            subprocess.check_output(["git", *args], cwd=cwd, env=self.env)
            .decode()
            .strip()
        )

    def clone(self, name):
        path = self.root / name
        self.git(self.root, "clone", "-q", "--no-local", str(self.server), str(path))
        return path

    def start(self, path, mode, actor="a"):
        p = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", WORKER, str(TOOLS), mode, actor],
            cwd=path,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )

        def stop():
            if p.poll() is None:
                p.kill()
                p.communicate(timeout=10)

        self.addCleanup(stop)
        return p

    def call(self, path, mode, expected=0, actor="a"):
        proc = self.start(path, mode, actor)
        out, err = proc.communicate(timeout=45)
        self.assertEqual(proc.returncode, expected, (out, err))
        return json.loads(out) if out else {}

    def test_V13_same_parent_race_one_winner_and_stale_rejected(self):
        stale = self.start(self.clone("stale"), "contend", "former")
        self.assertEqual(json.loads(stale.stdout.readline())["ready"], self.rev)
        forks = [
            self.start(self.seed, "contend", "first"),
            self.start(self.other, "contend", "second"),
        ]
        for proc in forks:
            self.assertEqual(json.loads(proc.stdout.readline())["ready"], self.rev)
        for proc in forks:
            proc.stdin.write("\n")
            proc.stdin.flush()
        results = [p.communicate(timeout=45) for p in forks]
        self.assertEqual(sorted(proc.returncode for proc in forks), [0, 3], results)
        i = next(i for i, p in enumerate(forks) if not p.returncode)
        won = json.loads(results[i][0])
        self.assertEqual(
            won["state"]["work"]["ticket"]["holder"], ["first", "second"][i]
        )
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta"), won["oid"])
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta^"), self.rev)
        fresh = self.clone("接手方")
        self.assertEqual(self.call(fresh, "inspect")["state"], won["state"])
        newer = self.call(fresh, "acquire", actor="successor")
        out, err = stale.communicate("\n", timeout=45)
        self.assertEqual(stale.returncode, 3, (out, err))
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta"), newer["oid"])
        self.assertEqual(
            self.call(self.seed, "inspect")["state"]["work"]["ticket"]["holder"],
            "successor",
        )

    def test_V13_other_project_identity_rejected(self):
        self.assertIn("error", self.call(self.other, "foreign", 3))
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta"), self.rev)

    def test_V14_metadata_preserves_clean_and_dirty_business_state(self):
        self.call(self.other, "receipt")
        self.assertEqual(self.git(self.other, "status", "--porcelain"), "")
        (self.seed / self.file).write_bytes(b"user changes\n")
        (self.seed / "local.notes").write_text("personal", encoding="utf-8")
        before = self.git(self.seed, "status", "--porcelain")
        self.call(self.seed, "receipt", actor="b")
        self.assertEqual(self.git(self.seed, "status", "--porcelain"), before)
        self.assertEqual((self.seed / self.file).read_bytes(), b"user changes\n")
        self.assertEqual(self.git(self.seed, "branch", "--show-current"), "main")
        self.assertEqual(
            self.call(self.other, "inspect")["state"]["schedule"]["owner"], "b"
        )

    def test_V16_interruption_before_and_after_remote_success(self):
        self.call(self.seed, "cut-before", 97)
        self.assertEqual(self.call(self.other, "inspect")["oid"], self.rev)
        self.call(self.seed, "cut-after", 97)
        remote = self.git(self.server, "rev-parse", "aidev-meta")
        self.assertNotEqual(remote, self.rev)
        self.assertEqual(self.git(self.seed, "rev-parse", "aidev-meta"), self.rev)
        self.assertFalse(self.call(self.seed, "send")["send"])
        self.assertFalse(self.call(self.other, "send")["send"])
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta"), remote)
        confirmed = self.call(self.other, "confirm")["state"]
        self.assertEqual(len(confirmed["effects"]), 1)
        self.assertEqual(
            next(iter(confirmed["effects"].values()))["state"], "confirmed"
        )
        self.assertFalse(self.call(self.seed, "send")["send"])

    def channel_interruption(self, edge):
        self.call(self.seed, "channel-" + edge, 97)
        path = self.root / "fake-channel"
        self.assertEqual(path.exists(), edge != "intent")
        self.assertFalse(self.call(self.other, "send")["send"])
        done = self.call(self.other, "channel-recover", actor="new")
        self.assertEqual(done["operation"]["state"], "confirmed")
        self.assertEqual(done["operation"]["key"], path.read_text())
        self.assertFalse(self.call(self.seed, "send")["send"])
        state = self.call(self.seed, "inspect")["state"]
        self.assertEqual(len(state["effects"]), 1)

    def test_V16_cut_after_intent(self):
        self.channel_interruption("intent")

    def test_V16_cut_after_channel_success(self):
        self.channel_interruption("success")

    def test_V16_cut_after_readback(self):
        self.channel_interruption("read")

    def test_V16_cut_after_writeback(self):
        self.channel_interruption("written")

    def test_V28_mutex_dies_with_process_and_atomic_replacement(self):
        first = self.start(self.other, "lock")
        self.assertEqual(json.loads(first.stdout.readline()), {"locked": True})
        second = self.start(self.other, "lock")
        second.communicate("\n", timeout=15)
        self.assertNotEqual(second.returncode, 0)
        first.kill()
        first.communicate(timeout=15)
        third = self.start(self.other, "lock")
        out, err = third.communicate("\n", timeout=15)
        self.assertEqual(third.returncode, 0, (out, err))
        self.call(self.other, "interrupt-replace", 97)
        self.assertEqual((self.other / self.file).read_bytes(), self.body)

    def test_V13_deleted_or_rewound_tip_does_not_allow_stale_writer(self):
        latest = self.call(self.seed, "acquire")["oid"]
        for old in (self.rev, ""):
            writer = self.start(self.other, "contend", "stale")
            self.assertEqual(json.loads(writer.stdout.readline())["ready"], latest)
            ref = "refs/heads/aidev-meta"
            if old:
                self.git(self.server, "update-ref", ref, old, latest)
            else:
                self.git(self.server, "update-ref", "-d", ref, latest)
            out, err = writer.communicate("\n", timeout=45)
            self.assertEqual(writer.returncode, 3, (out, err))
            self.assertEqual(
                self.git(self.server, "for-each-ref", "--format=%(objectname)", ref),
                old,
            )
            self.assertIn("error", self.call(self.other, "inspect", expected=3))
            self.git(self.server, "update-ref", ref, latest)
            self.assertEqual(self.call(self.other, "inspect")["oid"], latest)

    def test_V13_split_push_destination_and_mirror_rejected(self):
        second = self.root / "second.git"
        self.git(self.root, "init", "-q", "--bare", str(second))
        self.git(self.seed, "remote", "set-url", "--push", "origin", str(second))
        self.assertIn("读写地址", self.call(self.seed, "receipt", expected=3)["error"])
        self.assertEqual(self.git(second, "for-each-ref"), "")
        self.git(self.seed, "config", "--unset-all", "remote.origin.pushurl")
        self.git(self.seed, "config", "remote.origin.mirror", "true")
        self.assertIn("镜像", self.call(self.seed, "receipt", expected=3)["error"])
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta"), self.rev)

    def test_V14_coordination_ref_cannot_target_business_head(self):
        head = self.git(self.seed, "rev-parse", "HEAD")
        self.git(self.seed, "symbolic-ref", "refs/heads/aidev-meta", "refs/heads/main")
        self.assertIn("符号引用", self.call(self.seed, "receipt", expected=3)["error"])
        self.assertEqual(self.git(self.seed, "rev-parse", "HEAD"), head)
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta"), self.rev)

    def test_V14_fetch_preserves_business_fetch_head_and_tags(self):
        fetch = self.seed / ".git/FETCH_HEAD"
        fetch.write_bytes(b"original fetch marker\n")
        self.git(self.seed, "tag", "personal")
        self.git(self.seed, "config", "fetch.pruneTags", "true")
        self.call(self.seed, "receipt")
        self.assertEqual(fetch.read_bytes(), b"original fetch marker\n")
        self.assertEqual(self.git(self.seed, "tag", "-l"), "personal")

    def test_V16_unknown_readback_even_when_git_reports_push_success(self):
        self.assertIn(
            "结果未知", self.call(self.seed, "no-readback", expected=3)["error"]
        )
        remote = self.git(self.server, "rev-parse", "aidev-meta")
        self.assertNotEqual(remote, self.rev)
        self.assertFalse(self.call(self.seed, "send")["send"])
        self.assertFalse(self.call(self.other, "send")["send"])
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta"), remote)

    def test_V16_previously_seen_intent_not_lost_after_remote_rewind(self):
        self.call(self.seed, "cut-after", 97)
        after = self.git(self.server, "rev-parse", "aidev-meta")
        self.git(self.server, "update-ref", "refs/heads/aidev-meta", self.rev, after)
        self.call(self.seed, "send", expected=3)
        self.assertEqual(self.git(self.seed, "rev-parse", "aidev-meta"), after)
        self.assertEqual(self.git(self.server, "rev-parse", "aidev-meta"), self.rev)

    def test_V28_candidate_binary_file_boundaries_are_unambiguous(self):
        a, b = self.seed / "a", self.seed / "b"
        a.write_bytes(b"one")
        b.write_bytes(b"two")
        old = self.call(self.seed, "snapshot")["snapshot"]
        b.unlink()
        a.write_bytes(b'one\\0"b"-two')
        self.assertNotEqual(old, self.call(self.seed, "snapshot")["snapshot"])
