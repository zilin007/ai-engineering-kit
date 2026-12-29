"""Project quality gate. Called with cwd set to the project root by the trusted dispatcher."""

import ast
import base64
import datetime as dt
import hashlib
import json
import os
import re
from fnmatch import fnmatchcase
from pathlib import Path

from checks_run import (
    checked,
    commit_blobs,
    digest,
    environment,
    file_at,
    git,
    hashes,
    isolated,
    live_names,
    now,
    require,
    run_one,
    text,
)
from guard import check_python_tests

CASES = ("test", "acceptance", "contract", "consumer")
DERIVED = (".aidev/changes/", ".aidev/reports/")
GOVERNED = {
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
RULES = {
    "agents.md",
    "agents.override.md",
    ".gitconfig",
    ".gitlab-ci.yaml",
    "gemini.md",
    "claude.md",
    ".gitlab-ci.yml",
    ".gitattributes",
    ".gitignore",
    ".gitmodules",
}


def matches(path, patterns):
    return any(fnmatchcase(path, g) for g in patterns)


def owners(c, path):
    return {m for m, patterns in c["modules"].items() if matches(path, patterns)}


def protected(path):
    parts = path.casefold().split("/")
    return bool(set(parts) & GOVERNED) or parts[-1] in RULES


def _config(c):
    checks = c.get("checks")
    require(isinstance(checks, dict) and checks, "接入需要配置项目原生检查")
    for k, ch in checks.items():
        require(
            text(k)
            and isinstance(ch, dict)
            and ch.get("kind")
            in CASES + ("prepare", "lint", "build", "docs", "static", "quality"),
            f"检查类型错误 {k}",
        )
    require(
        any(ch["kind"] in CASES for ch in checks.values()), "接入至少需要一组真实测试"
    )
    require(isinstance(c.get("modules"), dict) and c["modules"], "请配置模块归属")
    for name, patterns in c["modules"].items():
        require(
            text(name)
            and isinstance(patterns, list)
            and patterns
            and all(map(text, patterns)),
            f"模块路径无效 {name}",
        )
    for field in ("protected_tests", "sensitive"):
        globs = c.get(field, [])
        require(
            isinstance(globs, list) and all(map(text, globs)),
            field + " 必须是路径模式数组",
        )
    rule_ids = set()
    for rule in c.get("boundaries", []):
        require(
            isinstance(rule, dict)
            and text(rule.get("id"))
            and rule.get("module") in c["modules"]
            and text(rule.get("pattern")),
            "架构约束需 id、module、pattern",
        )
        masks = rule.get("paths", ["*"])
        require(
            rule["id"] not in rule_ids
            and isinstance(masks, list)
            and masks
            and all(map(text, masks)),
            "架构约束 id 重复或路径范围为空",
        )
        rule_ids.add(rule["id"])
        try:
            re.compile(rule["pattern"])
        except re.error as exc:
            raise ValueError("架构约束正则无效 " + rule["id"]) from exc


def _policy(c):
    return digest(
        {
            k: c.get(k)
            for k in (
                "checks",
                "modules",
                "boundaries",
                "exceptions",
                "protected_tests",
                "sensitive",
            )
        }
    )


def _exceptions(c):
    allowed = set()
    for e in c.get("exceptions", []):
        require(
            isinstance(e, dict)
            and all(
                text(e.get(k))
                for k in (
                    "check",
                    "case",
                    "owner",
                    "reason",
                    "until",
                    "approval",
                    "mitigation",
                )
            ),
            "旧债须明确检查、用例、责任人、理由、期限、批准与补偿措施",
        )
        require(
            e["check"] in c["checks"] and (e["check"], e["case"]) not in allowed,
            "例外引用未知检查或重复",
        )
        require(
            dt.date.fromisoformat(e["until"])
            >= dt.datetime.now(dt.timezone.utc).date(),
            "已到期的存量故障例外 " + e["case"],
        )
        allowed.add((e["check"], e["case"]))
    return allowed


def _suite(c, ref=None, overlay=(), names=None, frozen=None):
    """All inputs checked before and after. Prep steps may create ignored build outputs."""
    with isolated(ref, overlay) as (root, paths):
        if frozen is not None:
            for path, body in frozen.items():
                file_at(root, path).write_bytes(body)
        before = hashes(root, paths)
        results = {}
        steps = sorted(
            c["checks"].items(),
            key=lambda pair: (pair[1]["kind"] != "prepare", pair[0]),
        )
        for k, ch in steps:
            if names is not None and k not in names and ch["kind"] != "prepare":
                continue
            result = run_one(root, k, ch)
            results[k] = result
            for path in result.get("report", {}).get("files", {}).values():
                require(path in before, f"{k} 用例不在原始项目输入中 {path}")
            require(
                before == hashes(root, paths),
                f"{k} 执行中改写了受控输入，不能采信该次结果",
            )
        return results


def _pass(c, results, previous=None):
    allowed = _exceptions(c)
    failures = set()
    for name, check in results.items():
        if "report" not in check:
            continue
        report = check["report"]
        require(not report["errors"], f"{name} 存在运行错误 {report['errors'][:5]}")
        require(
            not report["skipped"], f"{name} 有未经许可的跳过 {report['skipped'][:5]}"
        )
        failed = {(name, case) for case in report["failed"]}
        require(
            not (failed - allowed),
            f"{name} 检查不通过 {sorted(failed - allowed)[:5]}，日志 {check['log_name']}",
        )
        failures.update(failed)
        if previous is not None:
            prior = previous[name]["report"]
            for case, origin in prior.get("files", {}).items():
                require(
                    report.get("files", {}).get(case) == origin,
                    f"{name} 原用例来源丢失或变化 {case}",
                )
            lost = (set(prior["passed"]) | set(prior["failed"])) - (
                set(report["passed"]) | set(report["failed"])
            )
            regressed = set(prior["passed"]) - set(report["passed"])
            require(
                not lost and not regressed,
                f"{name} 原用例丢失或回退 {sorted(lost | regressed)[:5]}",
            )
    if previous is None:
        require(
            failures == allowed, "例外必须逐条对应当前基线的真实失败，不得预留未来例外"
        )
    return sorted([list(x) for x in failures])


def _boundaries(c, paths):
    applied = {}
    for path in paths:
        file = file_at(Path.cwd(), path, missing=True)
        if not file:
            continue
        for r in c.get("boundaries", []):
            if r["module"] not in owners(c, path) or not matches(
                path, r.get("paths", ["*"])
            ):
                continue
            txt = file.read_text(encoding="utf-8-sig")
            hit = re.search(r["pattern"], txt, re.MULTILINE)
            require(
                not hit,
                f"违反架构边界 {r['id']} {path} 第 {1 + txt.count(chr(10), 0, hit.start()) if hit else 0} 行",
            )
            applied.setdefault(r["id"], []).append(path)
    return applied


def baseline(c):
    """Initialize only against the observed checks and individually approved existing failures."""
    _config(c)
    paths = [path for path in live_names() if not protected(path)]
    unknown = [path for path in paths if not owners(c, path)]
    require(not unknown, "缺少模块映射 " + str(unknown[:12]))
    _boundaries(c, paths)
    results = _suite(c)
    outstanding = _pass(c, results)
    return {
        "schema": 6,
        "at": now(),
        "policy": _policy(c),
        "environment": environment(),
        "checks": results,
        "debt": outstanding,
        "owned_files": len(paths),
    }


def _criteria(c, p):
    _config(c)
    require(
        p["kind"] in ("feature", "fix", "docs", "refactor")
        and isinstance(p["criteria"], list)
        and p["criteria"],
        "需求类型或判据缺失",
    )
    files = set()
    ids = set()
    for a in p["criteria"]:
        require(
            text(a.get("id")) and text(a.get("text")) and a["id"] not in ids,
            "判据无效或重复",
        )
        ids.add(a["id"])
        if p["kind"] == "docs":
            continue
        require(
            a.get("check") in c["checks"]
            and c["checks"][a["check"]]["kind"] in CASES
            and text(a.get("case"))
            and text(a.get("test_file")),
            "判据需要 check、case 和 test_file " + a["id"],
        )
        require(type(a.get("red", False)) is bool, "red 必须是布尔值")
        files.add(checked(a["test_file"]))
    require(isinstance(p.get("fixtures", []), list), "fixtures 必须逐项列出相对文件")
    for path in p.get("fixtures", []):
        require(
            matches(checked(path), c.get("protected_tests", [])),
            "夹具必须列入受保护测试范围 " + path,
        )
        files.add(checked(path))
    require(files <= set(live_names()), "反例和夹具不能来自忽略文件")
    for path in files:
        require(
            not protected(path) and owners(c, path),
            f"反例或夹具必须归属已登记的业务或测试模块 {path}",
        )
        file_at(Path.cwd(), path)
    return sorted(files)


def _bind(a, report):
    expected = a["case"]
    origin = report.get("files", {}).get(expected)
    require(
        origin == a["test_file"],
        f"判据 {a['id']} 声明的测试文件与真实用例来源不符或缺少来源 {origin}",
    )
    require(
        expected in report["passed"] + report["failed"],
        f"判据 {a['id']} 未执行或跳过 {expected}",
    )


def _red(c, p, files, frozen=None):
    tested = {a["check"] for a in p["criteria"]}
    results = _suite(c, p["base"], files, tested, frozen)
    failed = []
    for a in p["criteria"]:
        r = results[a["check"]]["report"]
        _bind(a, r)
        require(not r["errors"], f"旧树执行异常不能作为业务反例 {r['errors']}")
        require(not r["skipped"], "旧树含未执行用例，不能作为反例")
        if a["case"] in r["failed"]:
            failed.append(a["id"])
        require(
            not a.get("red") or a["id"] in failed, f"指定反例 {a['id']} 在原实现未失败"
        )
    if p["kind"] in ("fix", "feature"):
        require(failed, "旧基线未重现任何目标断言失败，检查原反例是否被削弱")
    else:
        require(not failed, "重构基准的受保护行为需在旧版本通过")
    return sorted(failed), results


def check_line_endings(paths):
    """Keep frozen byte evidence reproducible when Git would clean CRLF to LF."""
    # Limit --eol to actual input paths. Avoid reading an entire large worktree,
    # and do not run user-defined Git clean filters to predict a conversion.
    names = sorted(path for path in paths if file_at(Path.cwd(), path, missing=True))
    if not names:
        return
    auto = git(
        "config", "--default=false", "--get", "core.autocrlf"
    ).strip().lower() not in (b"false", b"no", b"off", b"0")
    for offset in range(0, len(names), 32):
        rows = git(
            "--literal-pathspecs",
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "--eol",
            "-z",
            "--",
            *names[offset : offset + 32],
        )
        for row in rows.decode("utf-8").split("\0"):
            if not row:
                continue
            info, path = row.split("\t", 1)
            fields = info.split()
            if "w/crlf" not in fields and "w/mixed" not in fields:
                continue
            if "attr/-text" in fields:
                continue
            explicit = "attr/text" in fields or (
                "attr/text=auto" not in fields
                and any(x.startswith("eol=") for x in fields)
            )
            # Existing CRLF blobs are preserved by Git's auto mode.
            converts = explicit or (
                (auto or "attr/text=auto" in fields)
                and "i/crlf" not in fields
                and "i/mixed" not in fields
            )
            require(
                not converts,
                f"Git 可能把 CRLF 转换为 LF，导致证据与提交不一致。请先按项目换行策略核对并重新验证 {path}",
            )


def freeze(c, p):
    """Capture exact test/fixture bytes by digest and prove the overlay detects the old behavior."""
    files = _criteria(c, p)
    proof = {
        "base": p["base"],
        "policy": _policy(c),
        "at": now(),
        "kind": p["kind"],
        "criteria": digest(p["criteria"]),
    }
    if p["kind"] == "docs":
        return dict(proof, mode="documentation")
    check_line_endings(files)
    bodies = {path: file_at(Path.cwd(), path).read_bytes() for path in files}
    start = {path: hashlib.sha256(body).hexdigest() for path, body in bodies.items()}
    failed, results = _red(c, p, files, bodies)
    require(start == hashes(Path.cwd(), files), "反例执行期间输入变化")
    inputs = {
        path: base64.b64encode(body).decode("ascii") for path, body in bodies.items()
    }
    return dict(proof, files=start, failed=failed, checks=results, frozen_inputs=inputs)


def _docs(c, p):
    names = [k for k, ch in c["checks"].items() if ch["kind"] == "docs"]
    results = _suite(c, names=names) if names else {}
    return {
        "mode": "documentation",
        "checks": results,
        "passed": [a["id"] for a in p["criteria"]],
        "requires_observation": True,
    }


def _frozen_inputs(proof, files):
    source = proof.get("frozen_inputs", {})
    require(set(source) == set(files), "原始测试或夹具副本缺失，无法重放")
    result = {path: base64.b64decode(source[path], validate=True) for path in files}
    require(
        {path: hashlib.sha256(body).hexdigest() for path, body in result.items()}
        == proof["files"],
        "冻结测试或夹具的副本与摘要不符",
    )
    return result


def _recheck_prior(c, p, red, files):
    """A replacement must preserve earlier approved tests, even under the same ID."""
    previous = []
    seen = {digest(red["files"])}
    for proof in red.get("preserved", []):
        require(
            all(proof.get(k) == red[k] for k in ("criteria", "kind", "base", "policy")),
            "历史反例和本次批准范围不同，须重新核实",
        )
        key = digest(proof["files"])
        if key in seen:
            continue
        seen.add(key)
        inputs = _frozen_inputs(proof, files)
        failed, _ = _red(c, p, files, inputs)
        require(failed == proof["failed"], "历史反例在旧版的失败集合变化")
        checks = _suite(c, names={a["check"] for a in p["criteria"]}, frozen=inputs)
        for a in p["criteria"]:
            report = checks[a["check"]]["report"]
            _bind(a, report)
            require(
                not report["errors"]
                and not report["skipped"]
                and a["case"] in report["passed"],
                "历史反例在当前版本未通过 " + a["id"],
            )
        previous.append(dict(files=key, failed_on_base=failed, checks=checks))
    return previous


def run(c, p, red, consumer_checks=()):
    """Execute in the checked-out candidate or actual target. No caller-supplied test results."""
    files = _criteria(c, p)
    if p["kind"] == "docs":
        return _docs(c, p)
    require(
        red
        and red.get("policy") == _policy(c)
        and red.get("base") == p["base"]
        and red.get("criteria") == digest(p["criteria"])
        and red.get("kind") == p["kind"],
        "反例证据与计划或检查策略不符",
    )
    require(
        red.get("files") == hashes(Path.cwd(), files),
        "原始测试或夹具内容发生变化，须重审和重建反例，不能沿用旧结论",
    )
    inputs = _frozen_inputs(red, files) if "frozen_inputs" in red else None
    failed, replayed = _red(c, p, files, inputs)
    require(failed == red.get("failed"), "原失败集合未能在旧树重放")
    previous = _recheck_prior(c, p, red, files)
    reference = file_at(Path.cwd(), ".aidev/baseline.json")
    base = json.loads(reference.read_bytes())
    require(
        base.get("policy") == _policy(c), "基线检查规则已变化，需独立治理重新建基线"
    )
    results = _suite(c)
    outstanding = _pass(c, results, base["checks"])
    for name in consumer_checks:
        require(
            name in results
            and c["checks"][name]["kind"] in ("consumer", "contract")
            and not results[name]["report"]["failed"],
            "必需消费者检查不可豁免 " + name,
        )
    if outstanding:
        # The first passing maintenance baseline retires a formerly failed case.
        prior = _suite(c, p["base"], names={name for name, _case in outstanding})
        for name, case in outstanding:
            require(
                case in prior[name]["report"]["failed"]
                and case not in prior[name]["report"]["errors"],
                f"已消除的存量故障不可回归 {name} {case}",
            )
    require(red["files"] == hashes(Path.cwd(), files), "重放期间原始测试或夹具变化")
    for a in p["criteria"]:
        r = results[a["check"]]["report"]
        _bind(a, r)
        require(a["case"] in r["passed"], "关键判据不可豁免 " + a["id"])
    return {
        "at": now(),
        "checks": results,
        "debt": outstanding,
        "environment": environment(),
        "old_replay": replayed,
        "preserved_replay": previous,
        "passed": [a["id"] for a in p["criteria"]],
    }


def _signatures(path, body):
    """Surface common backwards-incompatible Python calls. Native consumers remain required."""
    try:
        root = ast.parse(body, filename=path)
    except SyntaxError as exc:
        raise ValueError(f"{path} 无法解析公共接口 {exc}") from exc
    signatures = {}

    def scan(items, prefix):
        for node in items:
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                signatures[prefix + node.name] = "class"
                scan(node.body, prefix + node.name + ".")
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or (
                node.name.startswith("_") and node.name != "__init__"
            ):
                continue
            args = node.args
            pos = [a.arg for a in args.posonlyargs + args.args]
            kw = {a.arg: v is None for a, v in zip(args.kwonlyargs, args.kw_defaults)}
            signatures[prefix + node.name] = dict(
                positional=pos,
                only=len(args.posonlyargs),
                required=len(pos) - len(args.defaults),
                keywords=kw,
                async_call=isinstance(node, ast.AsyncFunctionDef),
                static=sorted(
                    ast.unparse(d)
                    for d in node.decorator_list
                    if ast.unparse(d) in ("staticmethod", "classmethod", "property")
                ),
                vararg=bool(args.vararg),
                kwargs=bool(args.kwarg),
            )

    scan(root.body, "")
    return signatures


def _breaks(old, new):
    if old == "class" or new == "class" or not new:
        return old != new
    if old["async_call"] != new["async_call"] or old["static"] != new["static"]:
        return True
    if new["only"] > old["only"] or new["required"] > old["required"]:
        return True
    if new["positional"][: len(old["positional"])] != old["positional"]:
        return True
    if (old["vararg"] and not new["vararg"]) or (old["kwargs"] and not new["kwargs"]):
        return True
    for key, required in new["keywords"].items():
        if required and not old["keywords"].get(key):
            return True
    return bool(old["keywords"].keys() - new["keywords"].keys())


def _substantive(path, old, materials):
    # An excerpt must be in the body, not in a heading or a hidden comment.
    def body(value):
        value = re.sub(r"<!--.*?(?:-->|\Z)", "", value, flags=re.DOTALL)
        value = re.sub(r"(?m)^[^\n]+\n[ \t]*(?:=+|-+)[ \t]*$", "", value)
        return re.sub(r"(?m)^[ \t]*#.*$", "", value)

    def normalized(body):
        return re.sub(r"[\W_]+", "", body)

    current = body(file_at(Path.cwd(), path).read_text(encoding="utf-8-sig"))
    old = body(old)
    meaningful = normalized(current)
    require(
        len(meaningful) >= 4 and meaningful != normalized(old),
        f"要求受影响文档有实质更新 {path}",
    )
    if materials is not None:
        quote = materials.get(path)
        require(
            text(quote)
            and quote in current
            and len(normalized(quote)) >= 4
            and normalized(quote) not in normalized(old),
            "设计变化需提供该文件实际新增的正文摘录 materials." + path,
        )


def file_modes(paths):
    indexed = (
        {
            record.split("\t", 1)[1]: record[:6]
            for record in git("ls-files", "--stage", "-z").decode().split("\0")
            if "\t" in record
        }
        if os.name == "nt"
        else {}
    )
    out = {}
    for path in paths:
        f = file_at(Path.cwd(), path, missing=True)
        out[path] = (
            None
            if not f
            else indexed.get(path, "100644")
            if os.name == "nt"
            else "100755"
            if f.stat().st_mode & 0o111
            else "100644"
        )
    return out


def architecture(c, p, record):
    """Evaluate actual scope, textual rules, declared design deltas and independent semantic review."""
    _config(c)
    require(
        isinstance(record, dict)
        and record.get("decision") == "passed"
        and all(text(record.get(k)) for k in ("boundaries", "consumers"))
        and isinstance(record.get("evidence"), list)
        and record["evidence"]
        and all(text(i) for i in record["evidence"]),
        "需明确架构复核结论 decision=passed、boundaries、consumers 和 evidence 数组",
    )
    _criteria(c, p)
    require(
        not any(
            re.search(
                r"未通过|验证失败|尚未核实|未验证|无法确认|\b(?:failed|unverified|not passed)\b",
                value,
                re.IGNORECASE,
            )
            for value in [
                record["boundaries"],
                record["consumers"],
                *record["evidence"],
            ]
        ),
        "架构结论与复核证据冲突，需核实",
    )
    base = p["base"]
    blobs = commit_blobs(base)
    changed = set(
        git(
            "diff",
            "--name-only",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "-z",
            base,
            "--",
        )
        .decode()
        .split("\0")
    )
    changed.update(
        git("ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")
    )
    changed = {
        checked(path)
        for path in changed
        if path and not path.startswith(DERIVED + (".aidev/local/",))
    }
    require(changed, "没有可验证的业务差异")
    check_line_endings(changed)
    specs = set(p.get("specs", []))
    require(
        all(checked(path).endswith(".md") for path in specs),
        "正式规格必须是 Markdown 文件",
    )
    design = p.get("design_change")
    require(type(design) is bool, "缺少设计变更声明")
    require(
        not (design or p["kind"] == "feature") or specs,
        "新行为或架构变更需列明受影响规格",
    )
    require(set(p["modules"]) <= set(c["modules"]), "需求引用未知模块")
    design_docs = {".aidev/architecture/current.md", ".aidev/architecture/modules.md"}
    decision = f".aidev/architecture/decisions/{p['key']}.md"
    allowed_docs = design_docs | {decision} if design else set()
    materials = record.get("materials", {}) if design else None
    if design:
        require(isinstance(materials, dict), "materials 必须按文档路径提供实际新增条款")
    if design:
        require(
            design_docs & changed and decision in changed and decision not in blobs,
            "获批设计变更需同步受影响的现行架构或模块文档，并新增本次决策记录",
        )

    def old(path):
        return git("cat-file", "blob", blobs[path][0]) if path in blobs else b""

    for path in sorted(specs):
        require(
            not protected(path) or path.startswith(".aidev/specs/"),
            f"不能把工程规则当作规格 {path}",
        )
        doc = file_at(Path.cwd(), path)
        require(text(doc.read_text(encoding="utf-8-sig")), "正式规格为空 " + path)
        if design or p["kind"] == "feature":
            require(path in changed, "未更新受影响的规格 " + path)
    files = {a["test_file"] for a in p["criteria"] if a.get("test_file")} | set(
        p.get("fixtures", [])
    )
    observed = set()
    implementation_modules = set()
    breaks = []
    business = []
    document_types = (".md", ".txt", ".rst", ".adoc")
    for path in sorted(changed):
        if path in allowed_docs or path in specs:
            _substantive(path, old(path).decode("utf-8-sig"), materials)
            continue
        require(not protected(path), "受保护规则或未声明文档不可随需求改动 " + path)
        require(matches(path, p["scope"]), "超出已批准路径 " + path)
        modules = owners(c, path)
        require(
            modules and modules <= set(p["modules"]),
            f"模块未批准 {path} {sorted(modules)}",
        )
        observed.update(modules)
        business.append(path)
        if matches(path, c.get("protected_tests", [])):
            test = file_at(Path.cwd(), path, missing=True)
            require(test, "受保护测试或夹具不可删除 " + path)
            if path.endswith(".py"):
                check_python_tests(path, old(path), test.read_bytes())
        if (
            path not in files
            and not matches(path, c.get("protected_tests", []))
            and not path.lower().endswith(document_types)
            and p["kind"] != "docs"
        ):
            implementation_modules.update(modules)
        if p["kind"] == "docs":
            require(
                path.lower().endswith(document_types),
                "纯文档路径不得混入代码 " + path,
            )
        if (
            path.endswith(".py")
            and path in blobs
            and path not in files
            and not matches(path, c.get("protected_tests", []))
        ):
            prev = _signatures(path, old(path))
            f = file_at(Path.cwd(), path, missing=True)
            curr = _signatures(path, f.read_bytes()) if f else {}
            breaks.extend(
                path + "::" + key
                for key, signature in prev.items()
                if _breaks(signature, curr.get(key))
            )
    if p["kind"] != "docs":
        require(
            implementation_modules,
            "只有测试或资料变化，缺少实现",
        )
    if breaks:
        require(design, "未获准的 Python 接口不兼容变化 " + str(breaks))
        require(text(record.get("migration")), "需说明消费者迁移和回退依据")
    sensitive = [path for path in business if matches(path, c.get("sensitive", []))]
    if (
        sensitive
        or breaks
        or len(implementation_modules) > 1
        or record.get("consumer_checks")
    ):
        specific = [
            k
            for k, check in c["checks"].items()
            if check["kind"] in ("consumer", "contract")
        ]
        checked_consumers = record.get("consumer_checks", [])
        require(
            isinstance(checked_consumers, list)
            and checked_consumers
            and set(checked_consumers) <= set(specific),
            "高风险、跨模块或不兼容变更须配置 consumer/contract 并列明 consumer_checks",
        )
    applied = _boundaries(c, business)
    # Anchor compact human conclusions to a concrete reviewed input.
    anchors = changed | {a["case"] for a in p["criteria"] if a.get("case")}
    require(
        any(
            ref.strip() == item
            or ref.strip().startswith((item + ":", item + " ", item + "#"))
            for ref in record["evidence"]
            for item in anchors
        ),
        "架构证据须至少引用一项实际变更相对路径或验收用例 ID",
    )
    return dict(
        paths=sorted(changed),
        modes=file_modes(changed),
        modules=sorted(observed),
        rules=applied,
        breaking=breaks,
        sensitive=sensitive,
        evidence_digest=digest(record),
        at=now(),
    )
