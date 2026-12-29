"""Install the committed kit on its own sources, isolated from the maintainer's checkout."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def prepare(dest, window=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GIT_", "GH_", "GITHUB_"))
    }
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ALLOW_PROTOCOL="file",
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    dest = dest.resolve()
    if dest == ROOT or ROOT in dest.parents:
        raise ValueError("请使用源码树外的新目录")
    dest.mkdir(parents=True, exist_ok=False)

    def run(*args):
        p = subprocess.run(
            args,
            cwd=dest,
            env=env,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            check=True,
        )
        return p.stdout.strip()

    def git(*args):
        return run("git", *args)

    def flow(action):
        return json.loads(run(sys.executable, "-B", ".aidev/flow.py", action))

    def save(path, data):
        path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    # A SHA-256 source cannot be fetched into a default SHA-1 repository.
    fmt = git("-C", str(ROOT), "rev-parse", "--show-object-format")
    if fmt not in ("sha1", "sha256"):
        raise RuntimeError("无法确定来源 Git 对象格式")
    git("init", "-q", "-b", "main", f"--object-format={fmt}")
    git("config", "user.name", "Local kit check")
    git("config", "user.email", "fixture@invalid.test")
    git("config", "core.autocrlf", "false")
    git("fetch", "-q", "--no-tags", "--update-shallow", str(ROOT), "HEAD")
    git("switch", "-q", "-C", "main", "FETCH_HEAD")
    base = git("rev-parse", "HEAD")
    if git("status", "--porcelain") or run(
        "git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"
    ):
        raise RuntimeError("需要已提交的源码与干净的受跟踪文件")
    args = (
        sys.executable,
        "-B",
        str(ROOT / "install.py"),
        str(dest),
        "--provider",
        "github",
        "--target",
        "main",
    )
    run(*args, "--dry-run")
    if git("status", "--porcelain"):
        raise RuntimeError("预览改变了工作区")
    run(*args)
    template = dest / "guide/self"
    root = dest / ".aidev"
    for name in (
        "product.md",
        "specs/current.md",
        "architecture/current.md",
        "architecture/modules.md",
    ):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template / name, root / name)
    # Exercise real project supplements while retaining all mandatory package clauses.
    for name, rule in {
        "development": "安装与迁移遵守离线边界。检查运行时与模板须同时覆盖两种技能根。按模块契约复核 DEV-01、DEV-06 的位置与影响。",
        "testing": "按 guide/self-check.md 在 Linux Shell、原生 Windows PowerShell 核对同一用例集。workflow、hosting 是接入基线的两个检查，完整回归另查 CI。",
        "acceptance": "按 guide/acceptance.csv 对照实际提交、拒绝路径和未覆盖环境。hosting 只验证审批接口契约，独立审批以平台回读为准。",
    }.items():
        path = root / "standards" / (name + ".md")
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write("\n## 本仓库约束\n\n" + rule + "\n")
    cfg = json.loads((root / "project.json").read_bytes())
    patch = json.loads((template / "config.json").read_bytes())
    cfg["hosts"].update(patch.pop("hosts"))
    cfg.update(patch)
    if window:
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", window):
            raise ValueError("expected HH:MM")
        policy = root / "policy/maintenance.json"
        save(
            policy, dict(json.loads(policy.read_bytes()), cadence="daily", time=window)
        )
    save(root / "project.json", cfg)
    git("add", "-A")
    git("diff", "--cached", "--check")
    git("commit", "-qm", "Install project instructions and checks in the isolated copy")
    baseline = flow("baseline")
    if not baseline.get("ready") or baseline.get("debt"):
        raise RuntimeError(baseline)
    git("add", ".aidev/baseline.json", ".aidev/project.json")
    git("commit", "-qm", "Record local baseline for the kit")
    audit = flow("audit")
    view = json.loads(
        run(
            sys.executable,
            "-I",
            "-B",
            ".aidev/flow.py",
            "cycle",
            "--input",
            '{"intent":"consult"}',
        )
    )
    if (
        view.get("action") != "answer"
        or view.get("skill") != "aidev-sop"
        or view.get("required_followups")
        or not view.get("instructions")
        or git("branch", "--list", "aidev-meta")
    ):
        raise RuntimeError("隔离副本无法只读加载统一工程规程")
    if (
        not audit.get("ready")
        or audit.get("skills") != 1
        or audit.get("actions") != 63
        or audit.get("lifecycles") != ["change", "maintenance", "project"]
        or audit.get("history_issues")
        or audit["governance"]["installed"] != 59
        or len(audit["governance"]["controls"]) != 18
        or audit["governance"]["controls"]["TST-04"]["checks"]
        != ["workflow", "hosting"]
        or not audit["governance"]["controls"]["DEV-01"]["review_required"]
        or audit["governance"]["unchanged_templates"]
        or "self_review" not in audit["governance"]["external_gaps"]
        or git("status", "--porcelain")
        or git("remote")
    ):
        raise RuntimeError(audit)
    print(
        json.dumps(
            dict(
                object_format=fmt,
                source=base,
                target=git("rev-parse", "HEAD"),
                job=flow("care-schedule"),
                audit=audit,
            ),
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", type=Path, help="保存独立副本到仓库外不存在的目录")
    parser.add_argument(
        "--test-window",
        help="仅在副本内按项目时区设置每日测试窗口 HH:MM，不注册后台任务",
    )
    args = parser.parse_args()
    if args.keep:
        prepare(args.keep, args.test_window)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            prepare(Path(tmp) / "脚手架 自检", args.test_window)
