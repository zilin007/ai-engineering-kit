"""Install the single-source engineering kit. No project command, hook, agent or network call."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

DIST = Path(__file__).resolve().parent
PROJECT = ".aidev/project.json"
NATIVE = ".agents/skills"
PRIVATE = ".aidev/skills"
ENTRY = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md"}
GITHUB = ".github/workflows/aidev.yml"
GITLAB = ".gitlab-ci.yml"
SIDECAR = ".gitlab/ci/aidev.yml"
ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    subprocess.SubprocessError,
)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def decode(data):
    def unique(pairs):
        obj = {}
        for k, value in pairs:
            check(k not in obj, "JSON 重复字段 " + k)
            obj[k] = value
        return obj

    def invalid(value):
        raise ValueError("无效 JSON 数值 " + value)

    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)


def encode(obj):
    return (
        json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode()


def normalized(data):
    return data.replace(b"\r\n", b"\n") if data is not None else None


def git(root, *args, optional=False):
    # Do not let inherited repository variables select a different index or worktree.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_NO_LAZY_FETCH"] = "1"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    p = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", *args],
        cwd=root,
        env=env,
        capture_output=True,
        check=False,
        encoding="utf8",
        errors="replace",
    )
    if p.returncode and not optional:
        raise ValueError(p.stderr.strip() or f"git {args[0]} 失败")
    return p.stdout.rstrip("\r\n") if p.returncode == 0 else ""


def linked(path):
    if path.is_symlink():
        return True
    if os.name == "nt" and path.exists():
        return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return False


@contextmanager
def project_lock(root):
    # Share the same OS lock as the runtime across all linked worktrees.
    folder = (root / git(root, "rev-parse", "--git-common-dir")).resolve()
    lock = folder / "aidev6.lock"
    check(
        not linked(lock)
        and (not lock.exists() or (lock.is_file() and lock.stat().st_nlink == 1)),
        "异常项目锁",
    )
    with lock.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            if not lock.stat().st_size:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def path_for(root, name):
    parts = name.split("/")
    check(
        all(
            k
            and k.casefold() not in (".", "..", ".git")
            and not re.match(r"(?i)^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", k)
            and not re.search(r'[:\\\x00-\x1f*?"<>|]|[. ]$', k)
            for k in parts
        ),
        f"无效安装路径 {name!r}",
    )
    path = root
    for i, part in enumerate(parts):
        if path.is_dir():
            existing = next(
                (
                    a.name
                    for a in path.iterdir()
                    if a.name.casefold() == part.casefold() and a.name != part
                ),
                None,
            )
            check(existing is None, f"大小写冲突 {existing} / {part}")
        path /= part
        check(not linked(path), "拒绝链接或重解析点 " + name)
        if path.exists():
            check(
                path.is_dir() if i + 1 < len(parts) else path.is_file(),
                "文件与目录冲突 " + name,
            )
    return path


def read(root, name):
    f = path_for(root, name)
    return f.read_bytes() if f.exists() else None


def stage(plan, name, before, after):
    if normalized(before) != normalized(after):
        plan[name] = (before, after)


def publish_new(tmp, dst):
    # Both operations fail when another writer has already created the target.
    if os.name == "nt":
        os.rename(tmp, dst)
    else:
        os.link(tmp, dst)


def write_one(root, name, before, after):
    dst = path_for(root, name)
    check(read(root, name) == before, "预览后文件发生变化 " + name)
    if after is None:
        dst.unlink()
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(after)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if before is None:
                # Publish complete data without following or replacing a concurrent creation.
                if os.name != "nt" and name.endswith(".sh"):
                    tmp.chmod(0o700)
                publish_new(tmp, dst)
                return
            tmp.chmod(stat.S_IMODE(dst.stat().st_mode))
            check(read(root, name) == before, "写入时文件发生变化 " + name)
            os.replace(tmp, dst)
        finally:
            f.close()
            tmp.unlink(missing_ok=True)


def apply(root, plan):
    done = []
    try:
        for name, (old, new) in plan.items():
            write_one(root, name, old, new)
            done.append(name)
    except BaseException:
        for name in reversed(done):
            old, new = plan[name]
            try:
                write_one(root, name, new, old)
            except ERRORS as exc:
                print(f"无法自动撤回 {name}，保留现场。{exc}", file=sys.stderr)
        raise


def options(p):
    p.add_argument("directory", type=Path, help="项目 Git 根目录，安装时可用新目录")
    p.add_argument(
        "--provider", choices=("git", "github", "gitlab"), help="唯一主平台，默认 git"
    )
    p.add_argument(
        "--target", help="目标分支短名，默认远端 HEAD 或当前分支，新建默认 main"
    )
    p.add_argument(
        "--private-skills", action="store_true", help="只在 .aidev/skills 安装规范正文"
    )
    p.add_argument(
        "--ci", action="store_true", help="显式接入主平台的 CI 模板，需先审查"
    )
    p.add_argument(
        "--dry-run", action="store_true", help="只预览，不创建目录或改动文件"
    )


def repository(directory, allow_new):
    directory = directory.expanduser()
    check(not linked(directory), "请选择实际项目根目录，拒绝链接")
    root = directory.resolve()
    check(not DIST.is_relative_to(root), "发行包必须位于业务项目外")
    check(not root.is_relative_to(DIST), "请选择发行包以外的项目目录")
    check(not root.exists() or root.is_dir(), f"目标并非目录 {root}")
    new = not root.exists() or not any(root.iterdir())
    if new:
        check(allow_new, "迁移需要已有 Git 仓库")
    else:
        work = git(root, "rev-parse", "--show-toplevel", optional=True)
        check(work and Path(work).resolve() == root, "已有目录须指向 Git 工作树根目录")
    return root, new


def settings(root, new, args, previous=None):
    old = previous or {}
    existing = old.get("schema") == 6
    provider = (
        args.provider
        or old.get("provider")
        or old.get("platform", {}).get("primary", "git")
    )
    check(provider in ("github", "gitlab", "git"), "请指定唯一主平台")
    target = args.target or old.get("target")
    if not target and not new:
        remote = git(
            root,
            "symbolic-ref",
            "--quiet",
            "--short",
            "refs/remotes/origin/HEAD",
            optional=True,
        )
        target = remote.removeprefix("origin/") or git(
            root, "symbolic-ref", "--quiet", "--short", "HEAD", optional=True
        )
        check(target, "游离 HEAD 环境需要指定 --target")
    target = target or "main"
    check(
        not target.casefold().startswith(("-", "refs/", "aidev-meta/"))
        and target.casefold() not in ("head", "aidev-meta"),
        "请提供有效的目标分支短名",
    )
    git(None, "check-ref-format", "refs/heads/" + target)
    skills = PRIVATE if args.private_skills else old.get("skills", NATIVE)
    check(skills in (PRIVATE, NATIVE), "技能目录设置无效")
    if (
        not old
        and skills == NATIVE
        and any(
            (root / NATIVE / f.name).exists()
            for f in (DIST / "kit" / NATIVE).iterdir()
            if f.name.startswith("aidev-")
        )
    ):
        print(
            "原生技能目录有同名内容，保留原文件。改用私有根 .aidev/skills，请核验客户端加载路径。"
        )
        skills = PRIVATE
    if existing:
        check(
            (provider, target, skills)
            == (old.get("provider"), old.get("target"), old.get("skills")),
            "请通过治理变更切换现有项目的主平台、目标分支或技能目录",
        )
    return provider, target, skills


def check_inventory(files, package):
    """Never promote a stray distribution file into a managed project."""
    doc = files.get(".aidev/FILES.md", b"").decode("utf-8-sig")
    begin, end = ("<!-- aidev:inventory:" + k + " -->" for k in ("begin", "end"))
    check(
        doc.count(begin) == doc.count(end) == 1 and doc.index(begin) < doc.index(end),
        "缺失或重复的文件责任表 .aidev/FILES.md",
    )
    names = set()
    for row in doc.split(begin)[1].split(end)[0].splitlines():
        if not row.startswith("| `"):
            continue
        cells = [cell.strip() for cell in row[1:-1].split("|")]
        check(
            row.endswith("|")
            and len(cells) == 5
            and all(cells)
            and re.fullmatch(r"`[^`]+`", cells[0]),
            "文件责任、建立、复核或退出条件不完整 " + row[:90],
        )
        name = cells[0][1:-1]
        if name.startswith("S/"):
            name = package + name[2:]
        check(name not in names, "重复文件职责 " + name)
        names.add(name)
    check(
        names == files.keys(),
        "发行包和责任表不一致，整批取消 " + "、".join(sorted(names ^ files.keys())),
    )
    check(all(body.strip() for body in files.values()), "不得安装空白托管文件")


def kit_files(root, args, provider, target, skills, installed=None, *, migrating=False):
    base = DIST / "kit"
    check(not linked(base), "发行包目录不得为链接")
    result = {}
    for f in sorted(base.rglob("*")):
        if (
            set(f.relative_to(base).parts)
            & {"__pycache__", ".git", ".ruff_cache", ".pytest_cache"}
            or f.suffix in (".pyc", ".pyo")
            or f.name in (".DS_Store", "Thumbs.db")
        ):
            continue
        check(not linked(f), f"发行包不得包含链接 {f}")
        if f.is_file():
            name = f.relative_to(base).as_posix().replace(NATIVE + "/", skills + "/", 1)
            data = f.read_bytes()
            if skills != NATIVE and (
                f.suffix in (".md", ".json")
                or name in (".aidev/flow.py", ".aidev/forge.py")
            ):
                data = data.replace(NATIVE.encode(), skills.encode())
            result[name] = data
    package = f"{skills}/aidev-sop/"
    templates = package + "assets/templates/"
    for name in (
        "project.json",
        "product.md",
        "architecture/current.md",
        "architecture/modules.md",
        "standards/development.md",
        "standards/testing.md",
        "standards/acceptance.md",
        "policy/maintenance.json",
    ):
        check(templates + name in result, "缺少初始化模板 " + name)
        result[".aidev/" + name] = result[templates + name]
    for required in [
        PROJECT,
        *(
            ".aidev/" + name
            for name in (
                "flow.py",
                "flow.sh",
                "flow.ps1",
                "forge.py",
                "guard.py",
                "tools/python.sh",
                "tools/python.ps1",
                "tools/unittest_report.py",
                "tools/node_report.mjs",
            )
        ),
        *(
            package + "scripts/" + name
            for name in (
                "flow.py",
                "dispatcher.py",
                "governance.py",
                "common.py",
                "engine.py",
                "care.py",
                "checks_run.py",
                "verify.py",
                "gates.py",
                "reports.py",
                "forge.py",
                "tools/knowledge.py",
                "tools/__init__.py",
            )
        ),
        package + "SKILL.md",
        package + "references/routes.json",
        *ENTRY,
    ]:
        check(required in result, "发行包缺失 " + required)
    check(
        {k for k in result if k.endswith("/SKILL.md")} == {package + "SKILL.md"},
        "发行包应只含 aidev-sop 工程入口",
    )
    rules = decode(result[package + "references/routes.json"])
    refs = {ref for item in rules["actions"].values() for ref in item["references"]}
    check(
        refs
        and refs
        == {
            k[len(package) :]
            for k in result
            if k.startswith(package + "references/") and k.endswith(".md")
        },
        "工程规程不完整或缺少对应动作",
    )
    check_inventory(result, package)
    cfg = decode(result[PROJECT])
    if installed and not migrating:
        check(
            isinstance(installed.get("project_id"), str)
            and installed["project_id"].strip(),
            "原有项目缺少合法 project_id",
        )
        check(
            installed.get("source") == cfg["source"] and "release" not in installed,
            "已安装其他版本，请预览迁移差异",
        )
        result[PROJECT] = read(root, PROJECT)
    else:
        cfg.update(
            project_id=uuid.uuid4().hex,
            provider=provider,
            target=target,
            skills=skills,
            ready=False,
        )
        if migrating:
            check(
                isinstance(installed.get("project_id"), str)
                and installed["project_id"].strip(),
                "原项目缺少稳定身份，请先核实身份",
            )
            # Old executable check commands, host allow-lists and reviewer accounts
            # are deliberately not trusted automatically.
            for key, kind in (
                ("project_id", str),
                ("modules", dict),
                ("boundaries", list),
                ("timezone", str),
                ("protected_tests", list),
                ("sensitive", list),
            ):
                if isinstance(installed.get(key), kind):
                    cfg[key] = installed[key]
            if installed.get("review") == "independent":
                cfg["review"] = "independent"
        result[PROJECT] = encode(cfg)
    if args.ci:
        check(provider != "git", "选择 --ci 时需要 GitHub 或 GitLab 主平台")
        data = read(DIST, f"providers/{provider}.yml")
        check(data, "缺少 CI 发行模板")
        name = GITHUB if provider == "github" else GITLAB
        old = read(root, name)
        if name == GITLAB and old is not None and normalized(old) != normalized(data):
            name = SIDECAR
            print(
                "保留根流水线，交付 .gitlab/ci/aidev.yml。需在受审变更中核对 include、阶段和触发条件。"
            )
        result[name] = data
    return result


def extend_entry(name, original, block):
    if not original:
        return block
    original.decode("utf-8-sig")
    existing = normalized(original)
    if normalized(block).strip() in existing:
        check(
            existing.count(b"<!-- aidev:") == 2,
            "多个版本的项目入口并存，请先核实 " + name,
        )
        return original
    check(
        b"<!-- aidev:" not in existing, f"已有自定义或历史工程指令，需先对照合并 {name}"
    )
    newline = b"\r\n" if b"\r\n" in original else b"\n"
    return original + newline * 2 + normalized(block).replace(b"\n", newline)


def describe(plan):
    for name, (old, new) in sorted(plan.items()):
        print("创建" if old is None else "退役" if new is None else "更新", name)
    print("计划变动", len(plan), "个文件")


def install(args):
    root, new = repository(args.directory, True)
    existing = read(root, PROJECT)
    installed = decode(existing) if existing is not None else None
    check(
        existing is None or installed.get("schema") == 6,
        "发现旧版或未知项目，先运行 upgrade.py 预览",
    )
    provider, target, skills = settings(root, new, args, installed)
    print("项目", root, "主平台", provider, "目标", target, "技能", skills)
    files = kit_files(root, args, provider, target, skills, installed)
    plan = {}
    conflicts = []
    for name, data in files.items():
        before = read(root, name)
        if (
            before is None
            and installed
            and installed.get("ready")
            and name.startswith(
                (
                    ".aidev/architecture/",
                    ".aidev/standards/",
                    ".aidev/product.md",
                    ".aidev/policy/",
                )
            )
        ):
            conflicts.append(name + " 已缺失，请从审核过的提交恢复，不能用初始模板替代")
            continue
        if before is not None and normalized(before) != normalized(data):
            if name in ENTRY:
                data = extend_entry(name, before, data)
            elif installed and name.startswith(
                (
                    ".aidev/architecture/",
                    ".aidev/knowledge/",
                    ".aidev/standards/",
                    ".aidev/product.md",
                    ".aidev/policy/",
                )
            ):
                print("保留项目资料", name)
                continue
            else:
                conflicts.append(name)
                continue
        stage(plan, name, before, data)
    describe(plan)
    check(not conflicts, "整批取消，同名文件冲突 " + "、".join(conflicts))
    if args.dry_run:
        print("只读预览，不改动项目")
        return
    if new:
        root.mkdir(parents=True, exist_ok=True)
        check(not any(root.iterdir()), "新目录已被占用")
        git(root, "init", "-q", "-b", target)
    if plan:
        with project_lock(root):
            check(read(root, PROJECT) == existing, "安装期间项目配置已变化")
            apply(root, plan)
    print("安装完成，未提交。Agent 请按入口核实工程基线、工具和调度授权。")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    options(parser)
    try:
        install(parser.parse_args())
    except ERRORS as exc:
        parser.error(str(exc))
