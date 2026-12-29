"""Dependency-free diff policy. Load only from the pinned target in trusted CI.
A positive answer authorizes isolated testing, never merging or deployment.
"""

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

PROTECTED = {
    ".aidev",
    ".agents",
    ".github",
    ".gitlab",
    ".claude",
    ".gemini",
    ".codex",
    ".cursor",
    ".opencode",
}
ENTRY = {
    ".gitlab-ci.yml",
    ".gitlab-ci.yaml",
    "agents.md",
    "agents.override.md",
    "claude.md",
    "gemini.md",
    ".gitattributes",
    ".gitmodules",
    ".gitignore",
    ".gitconfig",
}
KEY = r"[0-9]{8}-[^/]+"


def check(condition, msg):
    if not condition:
        raise ValueError(msg)


def decode(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            check(key not in result, "受信材料含重复字段 " + key)
            result[key] = value
        return result

    return json.loads(raw, object_pairs_hook=unique)


def git(*args):
    return subprocess.check_output(
        ["git", "-c", "core.fsmonitor=false", *args],
        env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"},
    )


def check_python_tests(path, before, after):
    """Appending code can disable a test without deleting any diff line."""

    def cases(source):
        result = {}

        def collect(nodes, prefix):
            for node in nodes:
                if isinstance(node, ast.ClassDef):
                    collect(node.body, prefix + node.name + ".")
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    name = prefix + node.name
                    check(
                        name not in result,
                        "受保护测试中出现重名定义 " + path + " " + name,
                    )
                    result[name] = ast.dump(node)

        try:
            collect(ast.parse(source, filename=path).body, "")
        except SyntaxError as exc:
            raise ValueError("受保护测试无法解析 " + path) from exc
        return result

    old = cases(before)
    new = cases(after)
    check(
        all(new.get(k) == v for k, v in old.items()), "既有测试或夹具实现被改写 " + path
    )


def check_test(path, mode, base):
    check(mode != "D", "受保护用例被删除 " + path)
    if path.endswith(".py"):
        check_python_tests(
            path,
            git("show", base + ":" + path) if mode != "A" else b"",
            git("show", "HEAD:" + path),
        )
    patch = git(
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "-U0",
        base,
        "HEAD",
        "--",
        ":(literal)" + path,
    ).decode()
    in_hunk = False
    for line in patch.splitlines():
        check("Binary files" not in line, "验收文件必须为文本 " + path)
        if line.startswith("@@ "):
            in_hunk = True
        if not in_hunk:
            continue
        if line.startswith("-"):
            check(
                not line[1:].strip(),
                "原有断言、夹具或用例被删除或改写，需独立治理评审 " + path,
            )
        if line.startswith("+"):
            check(
                not re.search(
                    r"(?i)\b(?:skip\w*|xfail|todo|disabled|ignore|only|expectedFailure)\b",
                    line,
                ),
                "需核对是否弱化原验收 " + path,
            )


def inspect(base):
    check(
        re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", base), "必须提供权威目标完整 SHA"
    )
    check(
        git("merge-base", base, "HEAD").decode().strip() == base,
        "候选未包括指定目标，请集成最新目标并重验",
    )
    config = decode(git("show", base + ":.aidev/project.json"))
    check(config.get("schema") == 6, "旧版必须独立评审后迁移")
    diff = (
        git(
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--name-status",
            "--no-renames",
            "-z",
            base,
            "HEAD",
            "--",
        )
        .decode()
        .rstrip("\0")
        .split("\0")
    )
    check(len(diff) % 2 == 0, "没有可检验差异")
    keys = set()
    reports = set()
    business = False
    maintenance = False
    for mode, p in zip(diff[0::2], diff[1::2]):
        check(mode in ("A", "M", "D"), "变更类型需独立治理 " + p)
        check("\\" not in p and not re.search(r"[\x00-\x1f:]", p), "路径不可移植 " + p)
        if mode != "D":
            row = git("ls-tree", "HEAD", "--", ":(literal)" + p)
            check(
                row.startswith((b"100644 ", b"100755 ")),
                "不接受链接、子模块或非常规路径 " + p,
            )
            if p.startswith(
                (".aidev/changes/", ".aidev/reports/", ".aidev/knowledge/")
            ):
                check(row.startswith(b"100644 "), "派生资料必须为非可执行文件 " + p)
        if p.startswith(".aidev/changes/"):
            m = re.fullmatch(
                r"\.aidev/changes/("
                + KEY
                + r")/(?:plan\.json|delivery\.json|design\.md|evidence/v[1-9]\d*\.json)",
                p,
            )
            check(mode == "A" and m, "已有需求只读或存在非预期材料 " + p)
            keys.add(m.group(1))
        elif p.startswith(".aidev/reports/"):
            m = re.fullmatch(
                r"\.aidev/reports/(delivery|maintenance)/([^/]+)/v[1-9]\d*\.md", p
            )
            check(mode == "A" and m, "报告须按版本新增 " + p)
            if m.group(1) == "delivery":
                reports.add(m.group(2))
            else:
                maintenance = True
        elif p.startswith(".aidev/knowledge/"):
            check(
                mode != "D" and p.endswith((".md", ".json")),
                "知识删除或格式变更须独立治理复核 " + p,
            )
            maintenance = True
        elif (
            p.startswith((".aidev/architecture/", ".aidev/specs/"))
            or p == ".aidev/product.md"
        ):
            check(
                p.endswith(".md")
                and (not p.startswith(".aidev/architecture/decisions/") or mode == "A"),
                "架构决定只可追加，正式文档仅 Markdown " + p,
            )
            business = True
        else:
            parts = PurePosixPath(p.casefold()).parts
            check(
                not set(parts).intersection(PROTECTED) and parts[-1] not in ENTRY,
                "入口、配置、CI 与校验工具须独立治理 " + p,
            )
            if any(fnmatchcase(p, g) for g in config.get("protected_tests", [])):
                check_test(p, mode, base)
            business = True
    if maintenance:
        check(not business and not keys and not reports, "沉淀与业务须分别提交")
        return {"type": "maintenance", "keys": [], "base": base}
    check(business and keys and reports == keys, "需求、业务差异和报告必须对应")
    for key in keys:
        documents = {
            ".aidev/changes/" + key + "/" + s for s in ("plan.json", "delivery.json")
        }
        check(documents <= set(diff[1::2]), "缺少完整计划和交付清单 " + key)
    result = {"type": "business", "keys": sorted(keys), "base": base}
    if len(keys) == 1:
        result["key"] = next(iter(keys))
    return result


def signature(data):
    return hashlib.sha256(
        json.dumps(
            data,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def ledger(base, info):
    """Reject stale approval and feedback using the protected, separately fetched ledger."""
    cfg = decode(git("show", base + ":.aidev/project.json"))
    meta = "refs/heads/aidev-meta"
    head = git("rev-parse", "--verify", "HEAD").decode().strip()
    ledger_tip = git("rev-parse", "--verify", meta).decode().strip()
    state = decode(git("show", ledger_tip + ":state.json"))
    check(
        state["schema"] == 6
        and state["project_id"] == cfg["project_id"]
        and state["target"] == cfg["target"],
        "外部协调版本不属于当前项目与目标",
    )
    if info["type"] == "maintenance":
        paths = set(
            git(
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--name-only",
                "--no-renames",
                "-z",
                base,
                "HEAD",
                "--",
            )
            .decode()
            .split("\0")
        ) - {""}
        matches = []
        for item in state.get("care", {}).get("proposals", {}).values():
            if item.get("state") != "proposed" or paths != item["files"].keys():
                continue
            if not any(f.startswith(".aidev/reports/maintenance/") for f in paths):
                continue
            if not all(
                git("rev-parse", "HEAD:" + path).decode().strip() == oid
                for path, oid in item["files"].items()
            ):
                continue
            if any(
                i["source"] == item["report"]
                and i["blocking"]
                and i["state"] in ("open", "assigned")
                for i in state["issues"].values()
            ):
                continue
            if git("merge-base", item["base"], base).decode().strip() != item["base"]:
                continue
            # A new target may contain unrelated work, never silently overwrite an
            # intervening update to a card that the original proposal also edits.
            if item["base"] != base and git(
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--name-only",
                "-z",
                item["base"],
                base,
                "--",
                *(":(literal)" + p for p in sorted(paths)),
            ):
                continue
            matches.append(item["commit"])
        check(len(matches) == 1, "维护提案未登记、文件差异不符、来源过期或被退回")
        info["proposal"] = matches[0]
    changed = set(
        git(
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--name-only",
            "--no-renames",
            "-z",
            base,
            head,
            "--",
        )
        .decode()
        .split("\0")
    ) - {""}
    accounted = set()
    for key in info["keys"]:
        prefix = "HEAD:.aidev/changes/" + key + "/"
        plan = decode(git("show", prefix + "plan.json"))
        close = decode(git("show", prefix + "delivery.json"))
        w = state["work"][plan["id"]]
        check(
            w["key"] == plan["key"] == key and w["id"] == plan["id"] == close["id"],
            "身份不一致 " + key,
        )
        check(
            not any(
                i["work"] == w["id"]
                and i["blocking"]
                and i["state"] in ("open", "assigned")
                for i in state["issues"].values()
            ),
            "协调记录中有未解决的阻断反馈 " + key,
        )
        check(
            not w.get("cancelled")
            and not w.get("pause")
            and w.get("closed") == close
            and w["candidate"] == close["snapshot"]
            and close["plan"] == w["approval"]["version"] == w["proposal"],
            "关闭或批准失效 " + key,
        )
        check(
            w["review"].get("approved") is True and w["acceptance"]["passed"] is True,
            "复核与验收无效 " + key,
        )
        if w["approval"].get("kind") == "simulation":
            check(
                cfg["provider"] == "git" and not cfg.get("coord_remote"),
                "模拟批准只允许本地隔离演练",
            )
        if cfg["review"] == "independent":
            check(w["review"]["mode"] == "independent", "缺少独立复核 " + key)
        if w["review"]["mode"] == "independent":
            proof = w["review"]["proof"]
            actor = w["review"]["actor"].strip().casefold()
            check(
                proof["provider"] == cfg["provider"]
                and actor == proof["actor"].strip().casefold()
                and actor
                in {
                    i.strip().casefold()
                    for i in cfg["hosts"][cfg["provider"]]["reviewers"]
                }
                and actor not in {i.strip().casefold() for i in w["owners"]}
                and proof["base"] == base
                and proof["account_id"]
                and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", proof["head"]),
                "独立复核身份或版本错误 " + key,
            )
            check(
                git("merge-base", proof["head"], head).decode().strip() == proof["head"]
                and not git(
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--name-only",
                    proof["head"],
                    head,
                    "--",
                    ".",
                    ":(exclude).aidev/changes/**",
                    ":(exclude).aidev/reports/**",
                ),
                "独立复核后工程内容变化 " + key,
            )
        fields = (
            "proposal",
            "approval",
            "red",
            "candidate",
            "tasks",
            "architecture",
            "quality",
            "review",
            "acceptance",
        )
        check(
            signature({k: w[k] for k in fields}) == close["chain"],
            "候选证据链与协调记录不一致 " + key,
        )
        terms = {
            k: v
            for k, v in plan.items()
            if k not in ("base", "implementer", "presentation")
        }
        if git(
            "ls-tree", "HEAD", "--", ":(literal).aidev/changes/" + key + "/design.md"
        ):
            terms["design_document"] = (
                git("show", prefix + "design.md")
                .decode("utf-8-sig")
                .replace("\r\n", "\n")
                .replace("\r", "\n")
                .rstrip("\n")
            )
        check(signature(terms) == w["proposal"], "需求内容不是获批版本 " + key)
        check(
            close["base"] == base == plan["base"], "目标已前进，需同步并重新验证 " + key
        )
        check(
            signature(decode(git("show", "HEAD:" + close["evidence"])))
            == close["evidence_digest"],
            "交付证据与快照不一致 " + key,
        )
        report = (
            git("show", "HEAD:" + close["report"])
            .decode("utf-8-sig")
            .replace("\r\n", "\n")
        )
        check(signature(report) == close["report_digest"], "交付报告已改变 " + key)
        folder = ".aidev/changes/" + key + "/"
        accounted.update(
            folder + item for item in ("plan.json", "delivery.json", "design.md")
        )
        for receipt in [*w.get("superseded", []), close]:
            for field in ("report", "evidence"):
                path = receipt[field]
                if path not in changed:
                    continue
                body = git("show", "HEAD:" + path)
                data = (
                    decode(body)
                    if field == "evidence"
                    else body.decode("utf-8-sig").replace("\r\n", "\n")
                )
                check(
                    signature(data) == receipt[field + "_digest"],
                    "归档材料与原交付不一致 " + path,
                )
                accounted.add(path)
        manifest = w["architecture"]["manifest"]
        check(
            set(manifest) == set(w["architecture"]["paths"]) and manifest,
            "交付文件清单不完整 " + key,
        )
        for path, expected in manifest.items():
            check(path in changed, "实际缺少交付差异 " + path)
            present = git("ls-tree", head, "--", ":(literal)" + path)
            if "modes" in w["architecture"]:
                check(
                    (present[:6].decode() if present else None)
                    == w["architecture"]["modes"][path],
                    "交付文件模式已变化 " + path,
                )
            actual = (
                hashlib.sha256(git("show", head + ":" + path)).hexdigest()
                if present
                else None
            )
            check(actual == expected, "实现、测试或资料与交付内容不符 " + path)
            accounted.add(path)
        for path, sha in w["red"].get("files", {}).items():
            check(
                hashlib.sha256(git("show", "HEAD:" + path)).hexdigest() == sha,
                "冻结测试/夹具被改写 " + path,
            )
    if info["keys"]:
        check(
            changed <= accounted,
            "存在未登记的业务、报告或证据文件 " + str(sorted(changed - accounted)[:5]),
        )
    check(
        head == git("rev-parse", "--verify", "HEAD").decode().strip()
        and ledger_tip == git("rev-parse", "--verify", meta).decode().strip(),
        "策略核验期间候选或协调引用发生变化",
    )
    info["ledger"] = ledger_tip
    return info


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser()
    p.add_argument("--base", required=True)
    p.add_argument("--target", help="平台事件的真实目标短分支名")
    p.add_argument("--ledger", action="store_true", help="要求外部提前拉取受信协调分支")
    args = p.parse_args()
    try:
        decision = inspect(args.base)
        if args.target is not None:
            check(
                decode(git("show", args.base + ":.aidev/project.json"))["target"]
                == args.target,
                "平台事件的目标分支与受信配置不同",
            )
        print(
            json.dumps(
                ledger(args.base, decision) if args.ledger else decision,
                ensure_ascii=False,
            )
        )
    except (
        KeyError,
        TypeError,
        ValueError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(str(exc))
