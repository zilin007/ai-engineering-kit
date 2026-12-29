"""Repository primitives. No third-party runtime. All paths relative to the selected Git root."""

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

A = Path(".aidev")
LOCAL = A / "local"
REF = "refs/heads/aidev-meta"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def require(ok, message):
    if not ok:
        raise ValueError(str(message))


def filled(s):
    return (
        isinstance(s, str)
        and bool(s.strip())
        and s.strip().lower()
        not in ("todo", "tbd", "...", "待补充", "略", "-", "n/a", "ok")
    )


def canon(data):
    return json.dumps(
        data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def digest(obj):
    return hashlib.sha256(canon(obj)).hexdigest()


def safe(path):
    raw = os.fspath(path)
    p = Path(raw)
    require(
        p.parts
        and not p.is_absolute()
        and not p.drive
        and not p.anchor
        and all(
            s.casefold() not in (".git", "..")
            and not re.search(r'[. ]$|[\x00-\x1f*?"<>|]', s)
            and not re.match(r"(?i)^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", s)
            and ":" not in s
            and "\\" not in s
            for s in p.parts
        ),
        f"非法项目路径 {p}",
    )
    for part in (*reversed(p.parents), p):
        try:
            st = part.lstat()
        except FileNotFoundError:
            continue
        require(
            not (
                stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400
            )
            and (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)),
            f"不跟随链接或非常规文件 {part}",
        )
    return p


def decode(data):
    def unique(pairs):
        obj = {}
        for k, v in pairs:
            require(k not in obj, "JSON 中存在重复字段 " + k)
            obj[k] = v
        return obj

    def invalid(value):
        raise ValueError("无效 JSON 数值 " + value)

    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)


def load(path):
    return decode(safe(path).read_text(encoding="utf-8-sig"))


def save(path, obj):
    p = safe(path)
    p.parent.mkdir(exist_ok=True, parents=True)
    value = (
        obj
        if isinstance(obj, str)
        else json.dumps(
            obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
        )
        + "\n"
    )
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=p.parent, delete=False
        ) as f:
            tmp = Path(f.name)
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def process(*args, raw=None, fail=True, timeout=120):
    e = os.environ.copy()
    for key in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_NAMESPACE",
    ):
        e.pop(key, None)
    e.update(
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_REPLACE_OBJECTS="1",
    )
    r = subprocess.run(
        [
            "git",
            "-c",
            "core.quotepath=false",
            "-c",
            "core.fsmonitor=false",
            *map(str, args),
        ],
        check=False,
        input=raw,
        capture_output=True,
        env=e,
        timeout=timeout,
    )
    if fail and r.returncode:
        message = r.stderr.decode("utf-8", "replace")[:900]
        if args[0] in ("fetch", "push", "ls-remote"):
            message = "请检查远端权限、网络、最新共享版本和分支保护"
        raise ValueError("git " + str(args[0]) + " 失败 " + message)
    return r


def git(*args):
    return process(*args).stdout.decode("utf-8").rstrip("\n")


def oid(ref):
    r = process(
        "rev-parse",
        "--verify",
        "--quiet",
        "--end-of-options",
        str(ref) + "^{commit}",
        fail=False,
    )
    require(r.returncode in (0, 1), "Git 无法核对引用 " + str(ref))
    return r.stdout.decode().strip() if not r.returncode else ""


def branch():
    return git("branch", "--show-current")


def remote(c):
    name = c.get("coord_remote", "")
    require(
        not name or re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]*", name),
        "需授权的普通远端名",
    )
    return name


def target(c):
    return oid(
        ("refs/remotes/" + remote(c) + "/" if remote(c) else "refs/heads/")
        + c["target"]
    )


def validate_remote(name):
    """Reject split fetch/push destinations and implicit mirror publication."""
    require(name in git("remote").splitlines(), "协调远端未绑定")
    pull = git("remote", "get-url", "--all", name).splitlines()
    push = git("remote", "get-url", "--push", "--all", name).splitlines()
    require(len(pull) == 1 and pull == push, "协调远端必须有唯一、相同的读写地址")
    mirror = process("config", "--bool", "--get", f"remote.{name}.mirror", fail=False)
    require(
        mirror.returncode == 1
        or (not mirror.returncode and mirror.stdout.strip() == b"false"),
        "协调远端不可配置为镜像",
    )
    mappings = process("config", "--get-all", f"remote.{name}.fetch", fail=False)
    require(
        mappings.returncode in (0, 1)
        and all(
            ":" not in spec
            or spec.partition(":")[2].startswith(f"refs/remotes/{name}/")
            for spec in mappings.stdout.decode().splitlines()
        ),
        "协调远端的跟踪映射可能改动其他引用",
    )


def ledger_ref(ref):
    require(
        process("symbolic-ref", "-q", ref, fail=False).returncode == 1,
        "协调引用不得是符号引用 " + ref,
    )
    return oid(ref)


def available_ledger():
    require(
        "branch " + REF not in git("worktree", "list", "--porcelain").splitlines(),
        "协调分支已被其他工作树检出，暂停写入",
    )


def refresh(c):
    """Update only the named remote namespace. Preserve FETCH_HEAD and submodules."""
    name = remote(c)
    if not name:
        return
    validate_remote(name)
    tracking = "refs/remotes/" + name + "/aidev-meta"
    here = ledger_ref(REF)
    known = ledger_ref(tracking)
    if known and known != here:
        # Preserve a previously observed successor (including push-before-crash)
        # before pruning, even on a newly cloned device with no local branch.
        check_state(c, decode(git("show", known + ":state.json")))
        if (
            not here
            or not process(
                "merge-base", "--is-ancestor", here, known, fail=False
            ).returncode
        ):
            available_ledger()
            git("update-ref", "--no-deref", REF, known, here or "0" * len(known))
            here = known
        else:
            require(
                not process(
                    "merge-base", "--is-ancestor", known, here, fail=False
                ).returncode,
                "已同步的协调版本与本地分叉，保留现场",
            )
    help_text = process("fetch", "-h", fail=False)
    atomic = ["--atomic"] if b"--atomic" in help_text.stdout + help_text.stderr else []
    process(
        "fetch",
        "--no-tags",
        "--no-recurse-submodules",
        *atomic,
        "--no-write-fetch-head",
        "--refmap=",
        "--prune",
        "--no-prune-tags",
        name,
        "+refs/heads/*:refs/remotes/" + name + "/*",
    )
    shared = ledger_ref(tracking)
    if shared != here:
        require(
            shared
            and (
                not here
                or not process(
                    "merge-base", "--is-ancestor", here, shared, fail=False
                ).returncode
            ),
            "本地与远端协调记录分叉或远端记录已消失，保留现场",
        )
        check_state(c, decode(git("show", shared + ":state.json")))
        available_ledger()
        git("update-ref", "--no-deref", REF, shared, here or "0" * len(shared))


def check_state(c, state):
    require(
        state["project_id"] == c["project_id"]
        and state["target"] == c["target"]
        and state["schema"] == 6
        and type(state["rev"]) is int
        and state["rev"] >= 0
        and all(
            isinstance(state[k], dict) for k in ("work", "reports", "issues", "effects")
        ),
        "协调引用属于另一项目、目标或版本，或记录不完整",
    )


def read_state(c, ci=False):
    local = ledger_ref(REF)
    rev = local
    if remote(c) and not ci:
        other = ledger_ref("refs/remotes/" + remote(c) + "/aidev-meta")
        if other and other != local:
            require(
                not local
                or not process(
                    "merge-base", "--is-ancestor", local, other, fail=False
                ).returncode,
                "本地与已同步的协调版本分叉或远端落后，需先核对",
            )
            rev = other
    state = (
        decode(git("show", rev + ":state.json"))
        if rev
        else {
            "schema": 6,
            "project_id": c["project_id"],
            "target": c["target"],
            "rev": 0,
            "work": {},
            "reports": {},
            "issues": {},
            "effects": {},
        }
    )
    check_state(c, state)
    return rev, state


def commit_state(c, old, state, actor, action):
    """One single-parent advance. Never merge two competing decisions."""
    available_ledger()
    check_state(c, state)
    require(ledger_ref(REF) == old, "接管版本已变，请重新读取")
    previous = decode(git("show", old + ":state.json")) if old else None
    if old:
        check_state(c, previous)
    require(state["rev"] == (previous["rev"] if old else 0), "写入基于错误的协调代次")
    state["rev"] += 1
    state["last_event"] = {"actor": actor, "action": action, "at": now(), "parent": old}
    blob = process(
        "hash-object", "-w", "--stdin", raw=canon(state) + b"\n"
    ).stdout.strip()
    tree = (
        process("mktree", raw=b"100644 blob " + blob + b"\tstate.json\n")
        .stdout.strip()
        .decode()
    )
    new = git(
        "-c",
        "user.name=AI Engineering Ledger",
        "-c",
        "user.email=ledger@localhost.invalid",
        "commit-tree",
        tree,
        *(["-p", old] if old else []),
        "-m",
        f"aidev {state['rev']} {action}",
    )
    name = remote(c)
    if name:
        validate_remote(name)
        tracking = "refs/remotes/" + name + "/aidev-meta"
        require(ledger_ref(tracking) == old, "已观测的协调版本过期")
        # A plain fast-forward push can recreate a deleted branch or replay a rewound one.
        # Only a single-parent child of the exact expected tip may be published.
        require(
            git("rev-list", "--parents", "-n", "1", new).split()
            == [new] + ([old] if old else []),
            "协调写入不是预期版本的直接后继",
        )
        process(
            "push",
            "--porcelain",
            "--no-follow-tags",
            "--recurse-submodules=no",
            "--force-with-lease=" + REF + ":" + old,
            name,
            new + ":" + REF,
            fail=False,
        )
        seen = process("ls-remote", "--refs", name, REF, fail=False)
        require(
            not seen.returncode and seen.stdout.split() == [new.encode(), REF.encode()],
            "共享写入冲突或结果未知。刷新后核实，禁止强推",
        )
        current = ledger_ref(tracking)
        if current != new:
            require(current == old, "回读期间远端跟踪版本已变，请刷新对账")
            git("update-ref", "--no-deref", tracking, new, old or "0" * len(new))
    git("update-ref", "--no-deref", REF, new, old or "0" * len(new))
    return new


@contextmanager
def mutex():
    folder = Path(git("rev-parse", "--git-common-dir")).resolve()
    f = folder / "aidev6.lock"
    require(
        not f.is_symlink()
        and (
            not f.exists()
            or (
                f.is_file()
                and f.stat().st_nlink == 1
                and not getattr(f.lstat(), "st_file_attributes", 0) & 0x400
            )
        ),
        "异常锁路径",
    )
    with f.open("a+b") as io:
        if os.name == "nt":
            import msvcrt

            if not f.stat().st_size:
                io.write(b"0")
                io.flush()
            io.seek(0)
            msvcrt.locking(io.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(io.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def files():
    data = process(
        "ls-files", "-z", "--cached", "--others", "--exclude-standard"
    ).stdout.decode("utf-8")
    names = sorted(set(data.split("\0")) - {""})
    spellings = {}
    for name in names:
        for part in (name, *(p.as_posix() for p in Path(name).parents)):
            require(
                spellings.setdefault(part.casefold(), part) == part,
                "文件或目录大小写冲突 " + part,
            )
    return names


def snapshot():
    """Hash actual files, except bounded, separately validated derived material."""
    h = hashlib.sha256()
    modes = {
        entry.split("\t", 1)[1]: entry[:6]
        for entry in git("ls-files", "--stage", "-z").split("\0")
        if "\t" in entry
    }
    for f in files():
        if f.startswith((".aidev/changes/", ".aidev/local/", ".aidev/reports/")):
            continue
        path = safe(f)
        if not path.exists():
            continue
        require(path.is_file(), "需先声明子模块或目录边界 " + f)
        h.update(canon(f))
        h.update(
            b"x"
            if (os.name != "nt" and path.stat().st_mode & 0o111)
            or (os.name == "nt" and modes.get(f) == "100755")
            else b"-"
        )
        # A fixed-size digest frames arbitrary binary contents unambiguously.
        content = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(262144), b""):
                content.update(chunk)
        h.update(content.digest())
    return h.hexdigest()
