"""Migrate a recognized Git installation or legacy package to the single Skill. Preview by default, apply to a clean Git worktree, or undo the local migration."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from install import (
    DIST,
    ENTRY,
    ERRORS,
    GITHUB,
    GITLAB,
    NATIVE,
    PRIVATE,
    PROJECT,
    SIDECAR,
    apply,
    check,
    decode,
    describe,
    encode,
    extend_entry,
    git,
    kit_files,
    linked,
    normalized,
    options,
    path_for,
    project_lock,
    publish_new,
    read,
    repository,
    settings,
    stage,
)

INVENTORY = ".aidev/migration-v5.json"
CI = {GITHUB, GITLAB, SIDECAR, ".gitlab/ci/aidev-include.yml"}
START = b"<!-- aidev:v5:begin -->"
END = b"<!-- aidev:v5:end -->"


def sha(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def stock(index, name, data):
    return sha(normalized(data) if name.endswith(".md") else data) in index.get(
        name, []
    )


def existing_paths(root, parent):
    # Probe a fictitious child so ancestors are checked for links too.
    folder = path_for(root, parent + "/.aidev-path-check").parent
    if folder.exists():
        for f in sorted(folder.rglob("*")):
            check(not linked(f), f"拒绝迁移带链接的工程资料 {f}")
            if f.is_file():
                yield f.relative_to(root).as_posix()


def retained_files(root, revision):
    """Compare decisions and map legacy references without executing the old kit."""
    entries = {}
    for name in existing_paths(root, ".aidev/changes"):
        parts = name.split("/")
        if len(parts) >= 4:
            entries.setdefault(parts[2], {"files": []})["files"].append(
                "/".join(parts[3:])
            )
    active = []
    unresolved = []
    for key, fact in entries.items():
        base = f".aidev/changes/{key}/"
        fact["original"] = revision + ":" + base
        fact["old_claim"] = "closed" if "closed.json" in fact["files"] else "open"
        fact["status"] = (
            "unverified-history" if fact["old_claim"] == "closed" else "needs-mapping"
        )
        fact["migrated_to"] = None
        for fname in [
            "request.json",
            "plan.json",
            "closed.json",
            "state.json",
            "acceptance.json",
        ]:
            content = read(root, base + fname)
            if content is None:
                continue
            fact.setdefault("digests", {})[fname] = sha(content)
            try:
                obj = json.loads(content)
                if fname == "state.json" and obj.get("cancelled"):
                    fact["status"] = "cancelled"
                if fname == "plan.json" and obj.get("approval"):
                    fact["approval_reference"] = base + "plan.json#approval"
                if fname == "acceptance.json":
                    fact["observations_to_recheck"] = len(obj.get("criteria", []))
            except (ValueError, TypeError, AttributeError):
                fact.setdefault("unreadable", []).append(fname)
        review = read(root, base + "review.md")
        if review is not None and re.search(rb'"approved"\s*:\s*false', review):
            unresolved.append(base + "review.md")
        if fact["status"] == "needs-mapping":
            active.append(key)
        print(
            "影子对照", key, fact["old_claim"], "→", fact["status"], "旧授权须逐项核实"
        )
    retained = {}
    for folder in ("reviews", "reports", "knowledge", "maintenance"):
        retained[folder] = list(existing_paths(root, f".aidev/{folder}"))
        print("保留", folder, len(retained[folder]))
    # V5 used report-level resolution. No proof links a specific "resolved"
    # to a specific issue. Re-evaluate each objection, including older ones.
    for name in retained["reports"]:
        if "/receipts/" in name and name.endswith(".json"):
            try:
                if json.loads(read(root, name)).get("event") == "follow-up":
                    unresolved.append(name)
            except (ValueError, AttributeError):
                unresolved.append(name)
    branches = {}
    refs = git(
        root,
        "for-each-ref",
        "--format=%(refname) %(objectname)",
        "refs/heads",
        "refs/remotes",
    )
    seen = {revision: active}
    for row in refs.splitlines():
        ref, commit = row.rsplit(" ", 1)
        check(
            not re.fullmatch(r"refs/(heads|remotes/[^/]+)/aidev-meta", ref),
            "协调分支已存在，先确认原项目身份与旧版写入权限 " + ref,
        )
        if commit not in seen:
            names = set(
                git(
                    root,
                    "ls-tree",
                    "-rz",
                    "--name-only",
                    commit,
                    "--",
                    ".aidev/changes",
                ).split("\0")
            )
            seen[commit] = sorted(
                {
                    n.split("/")[2]
                    for n in names
                    if n.count("/") == 3
                    and n.endswith("/request.json")
                    and n.removesuffix("request.json") + "closed.json" not in names
                }
            )
        if seen[commit]:
            print("分支在办", ref, "、".join(seen[commit]))
            branches[ref] = {"commit": commit, "open": seen[commit]}
    print("需逐条核实的旧反馈和复核记录", len(unresolved))
    print(
        "已保留沉淀记录和游标。旧结论、旧授权、旧后台登记与平台状态均不自动继承。未访问远端。"
    )
    return {
        "from_release": 5,
        "from_commit": revision,
        "legacy": sorted(entries),
        "active": sorted(active),
        "entries": entries,
        "retained": retained,
        "unresolved": sorted(unresolved),
        "branches": branches,
        "old_config": revision + ":" + PROJECT,
        "old_baseline": revision + ":.aidev/baseline.json"
        if read(root, ".aidev/baseline.json") is not None
        else None,
        "knowledge_review": retained["knowledge"],
        "cursor_review": retained["maintenance"],
        "skill_map": SKILLS,
    }


# Paths relative to the single installed Skill. Keep the V5 identifiers in
# the shadow inventory so old records are traceable without loading old tools.
SKILLS = {
    "project-init": "references/project/bootstrap.md",
    "project-onboard": "references/project/bootstrap.md",
    "project-context": "references/operations/recovery.md",
    "handoff": "references/operations/recovery.md",
    "requirement-analysis": "references/change/proposal.md",
    "implementation-plan": "references/change/proposal.md",
    "architecture-design": "references/change/design.md",
    "design-change": "references/change/design.md",
    "test-design": "references/change/implementation.md",
    "development": "references/change/implementation.md",
    "acceptance": "references/change/delivery.md",
    "requirement-close": "references/change/delivery.md",
    "project-audit": "references/maintenance/knowledge.md",
    "knowledge-distill": "references/maintenance/knowledge.md",
    "maintenance-scheduler": "references/maintenance/scheduling.md",
    "sop": "SKILL.md",
    "architecture-review": "references/review/architecture.md",
    "quality-check": "references/review/quality.md",
    "code-review": "references/review/code.md",
    "reporting": "references/operations/reporting.md",
}


def upgrade_entry(name, before, data, index):
    if not before or stock(index, name, before):
        return data
    if START in before:
        check(before.count(START) == before.count(END) == 1, "旧入口边界不唯一 " + name)
        prefix, rest = before.split(START)
        body, suffix = rest.split(END)
        check(
            stock(index, name, START + body + END + b"\n"),
            "旧入口已定制，须对照合并 " + name,
        )
        nl = b"\r\n" if b"\r\n" in before else b"\n"
        return prefix + normalized(data).rstrip(b"\n").replace(b"\n", nl) + suffix
    check(
        b".aidev/" not in before and b"aidev:" not in before,
        "现有入口引用旧流程，需审阅 " + name,
    )
    return extend_entry(name, before, data)


def migration(root, args, head):
    cfg = decode(read(root, PROJECT) or b"{}")
    check(
        cfg.get("schema") == 5 and cfg.get("release") == "5.0.0",
        "仅支持已核对清单的 Git 安装、V5.0.0 或 V6.0.0，拒绝覆盖",
    )
    check(read(root, INVENTORY) is None, "已有迁移清单，先核对上次迁移状态")
    provider, target, skills = settings(root, False, args, cfg)
    oldroot = cfg.get("skills")
    check(oldroot in (".aidev/skills", ".agents/skills"), "无法确认原技能根")
    files = kit_files(root, args, provider, target, skills, cfg, migrating=True)
    index = json.loads(read(DIST, "upgrade-v5.json"))
    required = [
        ".aidev/runtime5.py",
        ".aidev/flow.py",
        ".aidev/guard.py",
        oldroot + "/aidev-sop/references/stages.json",
    ]
    required.extend(oldroot + "/aidev-" + name + "/SKILL.md" for name in SKILLS)
    for path in required:
        check(
            stock(index, path, read(root, path)),
            "旧版受信组件缺失或定制，须核实后再迁移 " + path,
        )
    if SIDECAR in files and stock(index, GITLAB, read(root, GITLAB)):
        files[GITLAB] = files.pop(SIDECAR)
    archive = retained_files(root, head)
    files[INVENTORY] = encode(archive)
    plan = {}
    conflicts = set()
    personal = (
        ".aidev/architecture/",
        ".aidev/product.md",
        ".aidev/standards/",
        ".aidev/knowledge/",
        ".aidev/maintenance/",
    )
    for name, data in files.items():
        old = read(root, name)
        if name in ENTRY:
            data = upgrade_entry(name, old, data, index)
        elif name != PROJECT and old is not None and not stock(index, name, old):
            if name.startswith(personal):
                if name.startswith(".aidev/standards/"):
                    print("保留定制规范，重新建立基线前逐条合并受审模板", name)
                else:
                    print("保留项目定制", name)
                continue
            if normalized(old) != normalized(data):
                conflicts.add(name)
        stage(plan, name, old, data)
    # Never treat a V5 baseline as a V6 check result. Its pre-migration commit
    # and the rollback journal retain the source material.
    old_base = read(root, ".aidev/baseline.json")
    if old_base is not None:
        check(
            git(
                root,
                "rev-parse",
                "--verify",
                head + ":.aidev/baseline.json",
                optional=True,
            ),
            "未跟踪的 baseline.json，需先核实",
        )
        stage(plan, ".aidev/baseline.json", old_base, None)
    for name in sorted(set(index) - set(files)):
        if name.startswith(personal):
            continue
        if name.startswith(
            (".aidev/skills/", ".agents/skills/")
        ) and not name.startswith(oldroot + "/"):
            continue
        old = read(root, name)
        if old is None:
            continue
        if name in CI:
            if not stock(index, name, old):
                if name == GITLAB and b".aidev" not in old:
                    continue
                conflicts.add(name)
                continue
            if not args.ci:
                conflicts.add(name + " (V5 CI 需审阅并使用 --ci)")
                continue
        if stock(index, name, old):
            stage(plan, name, old, None)
        elif name.endswith((".py", ".ps1", ".sh", ".mjs")) or name.startswith(
            oldroot + "/"
        ):
            conflicts.add(name)
        else:
            print("保留定制文档，需核对引用", name)
    describe(plan)
    check(
        not conflicts,
        "整批取消。先合并定制内容或解决冲突 " + "、".join(sorted(conflicts)),
    )
    return plan


def ledger_refs(root):
    rows = git(
        root,
        "for-each-ref",
        "--format=%(refname) %(objectname) %(symref)",
        "refs/heads",
        "refs/remotes",
    )
    refs = {}
    for row in rows.splitlines():
        ref, oid, *link = row.split()
        if re.fullmatch(r"refs/(heads|remotes/[^/]+)/aidev-meta", ref):
            check(not link, "协调版本为符号引用，请先核对 " + ref)
            refs[ref] = oid
    return refs


def check_work(root, cfg, refs, applying):
    pending = ".aidev/local/pending-new.json"
    if read(root, pending) is not None:
        print("本机新建记录待核实", pending)
        check(not applying, f"先在原工作树核对未完成的新建操作 {pending}")
    name = cfg.get("coord_remote", "")
    check(
        not name or re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]*", name), "协调远端名无效"
    )
    here = refs.get("refs/heads/aidev-meta")
    observed = refs.get(f"refs/remotes/{name}/aidev-meta") if name else None
    if name:
        print("仅核对已同步记录，未访问远端。请先同步并停止其他端写入。")
        check(not here or here == observed, "本地协调分支与已同步版本不一致，请先核实")
    seen = here or observed
    if not seen:
        check(not refs, "存在未绑定的协调版本，请先核实项目身份")
        return
    state = decode(git(root, "show", seen + ":state.json"))
    check(
        state.get("schema") == 6
        and state.get("project_id") == cfg["project_id"]
        and state.get("target") == cfg["target"]
        and type(state.get("rev")) is int
        and state["rev"] >= 0
        and all(
            isinstance(state.get(k), dict)
            for k in ("work", "reports", "issues", "effects")
        ),
        "协调记录属于另一项目、目标或版本，或已损坏",
    )
    active = [
        k
        for k, w in state["work"].items()
        if not w.get("cancelled")
        and not w.get("integrated")
        and not w.get("rejected_landing")
    ]
    print(
        "保留协调版本",
        seen,
        "工作",
        len(state["work"]),
        "反馈",
        len(state["issues"]),
        "外部操作",
        len(state["effects"]),
    )
    care = state.get("care", {})
    if care.get("active"):
        active.append("维护窗口 " + care["active"]["id"])
    if care.get("registration", {}).get("mode") == "scheduled":
        print(
            "需按原任务身份更新并回读宿主提示、执行端、时区与触发回执。迁移器不注册或停用任务。"
        )
    if active:
        print("在途需求或维护窗口", "、".join(active), "请先核实交付生效并处置未办事项")
        check(
            not applying,
            "存在在途需求或维护窗口，保留旧工作树和原记录，先按原授权处理后再升级",
        )


def replace_entry(name, old, new, index, tag):
    start = b"<!-- aidev:" + tag + b":begin -->"
    end = b"<!-- aidev:" + tag + b":end -->"
    check(
        old
        and old.count(start) == old.count(end) == 1
        and old.count(b"<!-- aidev:") == 2,
        "旧入口缺失或边界不唯一 " + name,
    )
    prefix, rest = old.split(start)
    body, suffix = rest.split(end)
    check(
        stock(index, name, start + body + end + b"\n"),
        "旧入口托管块已定制，须对照合并 " + name,
    )
    nl = b"\r\n" if b"\r\n" in body else b"\n"
    return prefix + normalized(new).rstrip(b"\n").replace(b"\n", nl) + suffix


def git_index(root, skills):
    """Select exactly one source tree. Never mix trust anchors across Git revisions."""
    manifest = decode(read(DIST, "upgrade-git.json"))
    package = skills + "/aidev-sop/"
    if not any(
        read(root, package + name) is not None
        for name in (
            "scripts/engine.py",
            "scripts/flow.py",
            "assets/templates/project.json",
        )
    ):
        return manifest["source_commit"], manifest["files"]
    release = manifest["single_skill"]
    hashes = release["files"].copy()
    if skills == PRIVATE:
        hashes.update(release["private"])
    index = {}
    templates = package + "assets/templates/"
    for path, digest in hashes.items():
        name = path.replace(NATIVE + "/", skills + "/", 1)
        index[name] = [digest]
        # The first unified installer copied these templates to project-owned
        # paths. Changed project copies require a review, never a blind overwrite.
        if name.startswith(templates):
            index[".aidev/" + name.removeprefix(templates)] = [digest]
    return release["source_commit"], index


def revision(root, args, head, cfg, refs):
    """Upgrade only known, unmodified distribution files. Keep all live project facts."""
    git_source = cfg.get("source") == "git" and "release" not in cfg
    check(
        (git_source or cfg.get("release") == "6.0.0")
        and isinstance(cfg.get("project_id"), str)
        and cfg["project_id"].strip(),
        "需要已核对的 Git 安装或 V6.0.0 和明确项目身份",
    )
    provider, target, skills = settings(root, False, args, cfg)
    check_work(root, cfg, refs, args.apply)
    if git_source:
        source, index = git_index(root, skills)
        print("按受审 Git 来源核对旧组件", source)
        tag = b"managed"
    else:
        index = decode(read(DIST, "upgrade-v6.json"))
        tag = b"v6"
    files = kit_files(root, args, provider, target, skills)
    check(decode(files[PROJECT])["source"] == "git", "目标来源不符")
    current = dict(cfg, source="git", ready=False)
    current.pop("release", None)
    files[PROJECT] = encode(current)
    if SIDECAR in files and stock(index, GITLAB, read(root, GITLAB)):
        files[GITLAB] = files.pop(SIDECAR)
    if not args.ci:
        for name in (GITHUB, GITLAB, SIDECAR):
            old = read(root, name)
            if old is None:
                continue
            if stock(index, name, old):
                template = "github" if name == GITHUB else "gitlab"
                check(
                    normalized(old)
                    == normalized(read(DIST, "providers/" + template + ".yml")),
                    "发现旧版 CI 模板，需先核实并使用 --ci " + name,
                )
            else:
                print("保留项目 CI，请单独核实", name)

    plan = {}
    conflicts = set()
    personal = (
        ".aidev/architecture/",
        ".aidev/product.md",
        ".aidev/standards/",
        ".aidev/policy/",
        ".aidev/knowledge/",
    )
    for name, data in files.items():
        old = read(root, name)
        if name in ENTRY:
            data = replace_entry(name, old, data, index, tag)
        elif name == PROJECT:
            check(decode(old) == cfg, "项目配置已变动")
        elif old is None:
            if name in index and name not in CI:
                conflicts.add(name + " (缺失)")
                continue
        elif name.startswith(".aidev/standards/"):
            if not stock(index, name, old):
                print("保留定制规范，重新建立基线前逐条合并受审模板", name)
                continue
        elif name.startswith(personal):
            print("保留项目资料", name)
            continue
        elif not stock(index, name, old) and (name in index or old != data):
            conflicts.add(name)
            continue
        stage(plan, name, old, data)
    # A distribution omission is not a retirement decision. Only the historical
    # move from 13 Skills retired files. Keep unrelated native/private Skills.
    legacy = ".aidev/engine.py" in index
    moved = {
        ".aidev/" + component + ".py"
        for component in (
            "care",
            "checks_run",
            "common",
            "dispatcher",
            "engine",
            "gates",
            "reports",
            "tools/knowledge",
            "verify",
        )
    }
    for name in sorted(index.keys() - files.keys() - CI):
        if name.startswith(personal):
            continue
        if name.startswith((NATIVE + "/", PRIVATE + "/")) and not name.startswith(
            skills + "/"
        ):
            continue
        former_skill = (
            name.startswith(skills + "/aidev-")
            and not name.startswith(skills + "/aidev-sop/")
            and name.endswith("/SKILL.md")
        )
        if not legacy or not (name in moved or former_skill):
            conflicts.add(name + " (发行包缺失，未授权退役)")
            continue
        old = read(root, name)
        if old is None or not stock(index, name, old):
            conflicts.add(name)
            continue
        stage(plan, name, old, None)
    base = ".aidev/baseline.json"
    before = read(root, base)
    if before is not None:
        check(
            git(root, "rev-parse", "--verify", head + ":" + base, optional=True),
            "基线未保存到 Git，须先核实",
        )
        stage(plan, base, before, None)
    print("保留项目配置和身份，迁移到 Git 维护后 ready=false，需重新实测基线")
    describe(plan)
    check(
        not conflicts,
        "整批取消。旧组件缺失或有定制，请逐项核对 " + "、".join(sorted(conflicts)),
    )
    return plan


def receipt(root):
    folder = Path(git(root, "rev-parse", "--absolute-git-dir"))
    journal = folder / "aidev-v6-rollback.json"
    check(not linked(journal), "拒绝链接形式的回退记录")
    return journal


def backup(root, head, plan, journal, refs):
    records = {}
    created_dirs = set()
    for name, (before, after) in plan.items():
        path = path_for(root, name)
        for parent in path.parents:
            if parent == root or parent.exists():
                break
            created_dirs.add(parent.relative_to(root).as_posix())
        check(read(root, name) == before, "预览后发生变动 " + name)
        records[name] = {
            "before": base64.b64encode(before).decode("ascii")
            if before is not None
            else None,
            "mode": stat.S_IMODE(path.stat().st_mode) & 0o777
            if before is not None
            else None,
            "expected": sha(after),
        }
    payload = encode(
        {
            "root": str(root),
            "head": head,
            "ledger": refs,
            "records": records,
            "created_dirs": sorted(created_dirs),
        }
    )
    with tempfile.NamedTemporaryFile(dir=journal.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            publish_new(tmp, journal)
        finally:
            stream.close()
            tmp.unlink(missing_ok=True)


def prune_empty(root, names):
    for folder in sorted(set(names), key=lambda s: -s.count("/")):
        path = path_for(root, folder + "/.aidev-path-check").parent
        if path.is_dir() and not any(path.iterdir()):
            try:
                path.rmdir()
            except OSError:
                print("目录被占用，保留", folder)


def rollback(root, journal, head, preview):
    check(journal.is_file(), "没有本工作树的回退记录")
    obj = decode(journal.read_bytes())
    check(
        ledger_refs(root) == obj.get("ledger", {}),
        "协调记录已变化，保留新事实，请审查后再切回旧规则",
    )
    check(
        str(root) == obj["root"] and head == obj["head"],
        "已切换工作树或产生新提交，请单独撤回迁移提交",
    )
    records = obj["records"]
    plan = {}
    for name, info in records.items():
        current = read(root, name)
        original = (
            base64.b64decode(info["before"], validate=True)
            if info["before"] is not None
            else None
        )
        if current == original:
            continue
        if os.name != "nt" and current is not None:
            mode = (
                info["mode"]
                if original is not None
                else (0o700 if name.endswith(".sh") else 0o600)
            )
            check(
                stat.S_IMODE(path_for(root, name).stat().st_mode) == mode,
                "迁移后权限已变化，保留现场 " + name,
            )
        check(sha(current) == info["expected"], "迁移后发生变动，保留现场 " + name)
        plan[name] = (current, original)
    describe(plan)
    check(
        not records
        or not git(root, "diff", "--cached", "--name-only", "HEAD", "--", *records),
        "管理文件已加入暂存区，请先核对再回退",
    )
    if not preview:
        apply(root, plan)
        if sys.platform != "win32":
            for name, info in records.items():
                if name in plan and info["mode"] is not None:
                    path_for(root, name).chmod(info["mode"] & 0o777)
        prune_empty(root, obj["created_dirs"])
        journal.unlink()
        print("已撤回本工作树的安装变动，未重置 Git，保留其他项目工作。")


def upgrade(args):
    root, _ = repository(args.directory, False)
    journal = receipt(root)
    head = git(root, "rev-parse", "--verify", "HEAD")
    if args.rollback:
        if args.dry_run:
            rollback(root, journal, head, True)
        else:
            with project_lock(root):
                check(git(root, "rev-parse", "HEAD") == head, "回退期间 HEAD 已变")
                rollback(root, journal, head, False)
        return
    refs = ledger_refs(root)
    status = git(root, "status", "--porcelain", "--untracked-files=normal")
    print("基线", head, "工作树", status or "干净")
    cfg = decode(read(root, PROJECT) or b"{}")
    if cfg.get("schema") == 6:
        plan = revision(root, args, head, cfg, refs)
    else:
        plan = migration(root, args, head)
    changed = [name for name, (before, _) in plan.items() if before is not None]
    if changed:
        tracked = set(git(root, "ls-files", "-z", "--", *changed).split("\0"))
        missing = sorted(set(changed) - tracked)
        check(not missing, "尚未纳入 Git，拒绝覆盖或退役 " + "、".join(missing))
    if not args.apply:
        print("仅预览，未修改文件。请在独立迁移分支核对差异。")
        return
    with project_lock(root):
        check(
            not status
            and not git(root, "status", "--porcelain", "--untracked-files=normal"),
            "应用前请使用干净的独立工作树",
        )
        check(git(root, "rev-parse", "HEAD") == head, "迁移期间基线发生变化")
        check(ledger_refs(root) == refs, "迁移期间协调版本发生变化")
        if cfg.get("schema") == 6:
            check(
                read(root, ".aidev/local/pending-new.json") is None,
                "迁移期间出现未完成的新建操作",
            )
        check(not journal.exists(), "已有回退记录，须先核实原迁移状态")
        backup(root, head, plan, journal, refs)
        apply(root, plan)
    prune_empty(
        root,
        [
            name.rsplit("/", 1)[0]
            for name, (_, new) in plan.items()
            if new is None and name.startswith((".aidev/skills/", ".agents/skills/"))
        ],
    )
    print(
        "已应用迁移，项目仍需核实基线和在途需求。未提交、未注册调度。提交前可用 --rollback 撤回。"
    )


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__)
    options(p)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true", help="应用到当前干净的迁移工作树")
    g.add_argument(
        "--rollback", action="store_true", help="撤回未提交的本次迁移，支持 --dry-run"
    )
    try:
        args = p.parse_args()
        check(not (args.apply and args.dry_run), "不能同时指定 --apply 和 --dry-run")
        upgrade(args)
    except ERRORS as e:
        p.error(str(e))
