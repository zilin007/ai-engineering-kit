"""Inventory and policy for the installed workspace. No registry or cache writes."""

import hashlib
import re
from pathlib import Path

from common import A, digest, filled, git, load, process, require, safe

TABLE = ".aidev/FILES.md"
MIGRATION = ".aidev/migration-v5.json"
ENTRIES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md"}
STANDARDS = {
    "DEV": ".aidev/standards/development.md",
    "TST": ".aidev/standards/testing.md",
    "ACC": ".aidev/standards/acceptance.md",
}
# The materials are selected by the existing route, never by business data.
SCOPES = {
    "DEV": "new design propose approve implement architecture review verify resolve close",
    "TST": "new propose red implement architecture verify review accept resolve close ci",
    "ACC": "new design propose approve review accept close integrate report feedback resolve wait-target wait-evidence care-finish care-publish care-reconcile ci",
}
KEY = r"[0-9]{8}-[^/]+"
DYNAMIC = re.compile(
    r"\.aidev/(?:specs/(?:[^/]+/)*[^/]+\.md"
    rf"|architecture/decisions/{KEY}\.md"
    rf"|changes/{KEY}/(?:plan\.json|design\.md|delivery\.json|evidence/v[1-9]\d*\.json)"
    rf"|reports/delivery/{KEY}/v[1-9]\d*\.md"
    r"|reports/maintenance/[a-f0-9]{24}/v1\.md"
    r"|knowledge/cards/[\w-]+\.md)"
)


def standard_ids(prefix):
    return [f"{prefix}-{n:02d}" for n in range(1, 7)]


def for_action(action):
    return {
        path: standard_ids(prefix)
        for prefix, path in STANDARDS.items()
        if action in SCOPES[prefix].split() or action in ("baseline", "first-commit")
    }


def text(path):
    data = safe(path).read_text(encoding="utf-8-sig")
    require(data.strip(), "托管文件为空 " + path)
    return data


def controls(c):
    """Check structure, not the truth of a human judgement."""
    result = {}
    mapping = c.get("standard_checks", {})
    require(isinstance(mapping, dict), "standard_checks 应为条款与检查名数组的映射")
    for prefix, path in STANDARDS.items():
        sections = re.split(r"^##[ \t]+", text(path), flags=re.M)[1:]
        seen = set()
        for section in sections:
            heading, _, body = section.partition("\n")
            if not re.match(r"(?:DEV|TST|ACC)-", heading):
                continue  # allow project-specific supplements
            code, _, title = heading.partition(" ")
            require(
                code in standard_ids(prefix) and code not in seen and filled(title),
                f"{path} 条款重复、错位或未命名 {code}",
            )
            seen.add(code)
            for field in ("适用与责任", "要求", "证据与处置"):
                hits = re.findall(r"^\*\*" + field + r"\*\*[ \t]+(.+)$", body, re.M)
                require(
                    len(hits) == 1 and filled(hits[0]) and "待填" not in hits[0],
                    f"{path} {code} 需声明{field}",
                )
            names = mapping.get(code, [])
            require(
                isinstance(names, list)
                and (code not in mapping or names)
                and all(filled(n) and n in c["checks"] for n in names)
                and len(set(names)) == len(names),
                "未知、空白或重复的项目检查 " + code,
            )
            result[code] = dict(path=path, title=title, checks=names)
        missing = set(standard_ids(prefix)) - seen
        require(not missing, path + " 缺少治理条款 " + "、".join(sorted(missing)))
    require(not mapping.keys() - result.keys(), "standard_checks 含未登记条款")
    reviews = c.get("standard_reviews", [])
    require(
        isinstance(reviews, list)
        and all(filled(n) and n in result for n in reviews)
        and len(set(reviews)) == len(reviews),
        "standard_reviews 含未知或重复的复核条款",
    )
    for code, rule in result.items():
        rule["review_required"] = code in reviews
    return result


def validate_review(c, w, observations):
    """Require an actual candidate location for every project-mandated judgement."""
    required = set(c.get("standard_reviews", []))
    require(
        isinstance(observations, dict) and required == observations.keys(),
        "复核需逐项说明以下条款 " + "、".join(sorted(required)),
    )
    for code, observation in observations.items():
        require(
            isinstance(observation, dict)
            and set(observation) == {"paths", "finding"}
            and filled(observation["finding"])
            and isinstance(observation["paths"], list)
            and observation["paths"]
            and all(
                filled(n) and n in w["architecture"]["paths"]
                for n in observation["paths"]
            ),
            "复核应指明本候选的实际变更文件与发现 " + code,
        )
    return observations


def inventory(package):
    doc = text(TABLE)
    begin, end = ("<!-- aidev:inventory:" + k + " -->" for k in ("begin", "end"))
    require(
        doc.count(begin) == doc.count(end) == 1 and doc.index(begin) < doc.index(end),
        TABLE + " 安装清单缺失或重复",
    )
    names = set()
    for row in doc.split(begin)[1].split(end)[0].splitlines():
        if not row.startswith("| `"):
            continue
        cells = [cell.strip() for cell in row[1:-1].split("|")]
        require(
            row.endswith("|")
            and len(cells) == 5
            and all(cells)
            and re.fullmatch(r"`[^`]+`", cells[0]),
            TABLE + " 文件职责不全",
        )
        path = cells[0][1:-1]
        if path.startswith("S/"):
            path = package + path[2:]
        require(
            path not in names
            and (path in ENTRIES or path.startswith((".aidev/", package))),
            TABLE + " 范围或名称冲突 " + path,
        )
        names.add(path)
    require(
        ENTRIES | set(STANDARDS.values()) | {TABLE} <= names, TABLE + " 核心清单不完整"
    )
    return names


def history():
    if not safe(MIGRATION).is_file():
        return set()
    inventory = load(MIGRATION)
    old = {p for batch in inventory["retained"].values() for p in batch}
    for key, record in inventory["entries"].items():
        old.update(".aidev/changes/" + key + "/" + name for name in record["files"])
    return old


def files(c):
    """Inspect only our reserved paths. Other project files stay outside our ownership."""
    package = c["skills"] + "/aidev-sop/"
    required = inventory(package)
    paths = dict.fromkeys(sorted(required), "installed")
    pinned = set(ci_paths(c))
    if c["ready"]:
        pinned.add(".aidev/baseline.json")
    if safe(MIGRATION).is_file():
        pinned.add(MIGRATION)
    tracked = set(
        git("ls-files", "-z", "--", ".aidev", package, *sorted(ENTRIES | pinned)).split(
            "\0"
        )
    ) - {""}
    local = sorted(n for n in tracked if n.casefold().startswith(".aidev/local/"))
    require(not local, "本地资料禁止纳入版本控制 " + "、".join(local[:5]))
    missing = (required | pinned) - tracked
    require(
        not missing,
        "托管文件未纳入 Git，请核对忽略规则和暂存状态 "
        + "、".join(sorted(missing)[:5]),
    )
    untracked = set(git("ls-files", "-zo", "--", ".aidev", package).split("\0")) - {""}
    legacy = history()
    for name in sorted((tracked | untracked) - required):
        if (
            name in pinned
            or name.startswith(".aidev/local/")
            or (
                "__pycache__" in Path(name).parts
                and name.endswith((".pyc", ".pyo"))
                and name in untracked
            )
        ):
            continue
        if name in legacy:
            paths[name] = "migration-history"
        elif name in (MIGRATION, ".aidev/baseline.json") or DYNAMIC.fullmatch(name):
            paths[name] = "conditional"
        else:
            raise ValueError("未登记的工程文件，保留现场并核实归属 " + name)
        require(safe(name).is_file(), "托管资料缺失 " + name)
    for name in sorted(pinned):
        paths[name] = "conditional"
    return paths


def ci_paths(c):
    by_provider = {
        "github": (".github/workflows/aidev.yml",),
        "gitlab": (".gitlab/ci/aidev.yml", ".gitlab-ci.yml"),
    }
    return [p for p in by_provider.get(c["provider"], ()) if safe(p).is_file()]


def contract(c):
    """Freeze policy inputs, not editable business specifications or team text outside markers."""
    fixed = {}
    for name in sorted(ENTRIES):
        body = text(name)
        blocks = re.findall(
            r"<!-- aidev:managed:begin -->.*?<!-- aidev:managed:end -->", body, re.S
        )
        require(
            len(blocks) == 1
            and body.count("<!-- aidev:") == 2
            and c["skills"] + "/aidev-sop/SKILL.md" in blocks[0],
            "入口受管段不一致 " + name,
        )
        fixed[name] = digest(blocks[0])
    for name in (
        TABLE,
        *STANDARDS.values(),
        ".aidev/policy/maintenance.json",
        ".aidev/.gitignore",
        ".aidev/.gitattributes",
        ".aidev/product.md",
    ):
        fixed[name] = digest(text(name))
    for name in ci_paths(c):
        fixed[name] = digest(text(name))
    if safe(MIGRATION).is_file():
        fixed[MIGRATION] = digest(text(MIGRATION))
    return fixed


def untailored(c):
    package = Path(c["skills"]) / "aidev-sop/assets/templates"
    return [
        code
        for code, path in STANDARDS.items()
        if safe(path).is_file()
        and safe(package / Path(path).relative_to(A)).is_file()
        and text(path) == text((package / Path(path).relative_to(A)).as_posix())
    ]


def gaps(c):
    pending = ["protected_merge_unverified", "production_release_unverified"]
    if untailored(c):
        pending.append("unchanged_standard_templates")
    if c["review"] == "self":
        pending.append("self_review")
    if not c.get("coord_remote"):
        pending.append("no_shared_ledger")
    if not c.get("standard_checks"):
        pending.append("no_explicit_check_mapping")
    if not c.get("standard_reviews"):
        pending.append("no_required_clause_review")
    if not c.get("boundaries"):
        pending.append("no_boundary_rules")
    return pending


def proof(c, w):
    fixed = load(A / "baseline.json")["governance"]
    checks = w["quality"]["result"].get("checks", {})

    def outcome(name):
        result = checks.get(name)
        if result is None:
            return "not_run"
        if result.get("exit") != 0 or result.get("report", {}).get("failed"):
            return "debt"
        return "passed"

    observed = {
        code: {n: outcome(n) for n in names}
        for code, names in c.get("standard_checks", {}).items()
    }
    return dict(
        fingerprint=digest(fixed),
        observed=observed,
        external_gaps=gaps(c),
        standard_checks=c.get("standard_checks", {}),
    )


def validate(c, baseline=None):
    fixed = contract(c)
    if baseline is not None:
        previous = baseline.get("governance", {})
        changed = sorted(
            n for n in fixed.keys() | previous.keys() if fixed.get(n) != previous.get(n)
        )
        require(not changed, "托管资料偏离受审基线，需独立治理 " + "、".join(changed))
    for name in ("archive_days", "log_review_days"):
        value = c.get(name)
        require(type(value) is int and 0 < value <= 36500, "留存复查期限无效 " + name)
    checks = controls(c)
    items = files(c)
    for path, kind in items.items():
        if kind == "installed":
            require(safe(path).is_file(), "缺失托管文件 " + path)
    for name in (
        ".aidev/product.md",
        ".aidev/architecture/current.md",
        ".aidev/architecture/modules.md",
    ):
        body = text(name)
        require(
            "待填" not in body
            and any(
                filled(line) and not line.lstrip().startswith("#")
                for line in body.splitlines()
            ),
            "先按现有事实与人的决定完善 " + name,
        )
    return fixed, checks, items


def audit_records(items, meta, scope):
    """Reconcile visible records only. Other branches may legitimately be absent."""
    jobs = {w["key"]: w for w in meta["work"].values()}
    signed = {}
    for key, w in jobs.items():
        # A worktree may legitimately be on main while another branch is active.
        # Reconcile a visible closed change as a unit, not isolated filenames.
        closed = w.get("closed")
        if not closed:
            continue
        folder = ".aidev/changes/" + key + "/"
        plan, delivery = folder + "plan.json", folder + "delivery.json"
        bundle = {plan, delivery, closed["report"], closed["evidence"]}
        if not bundle.intersection(items):
            continue
        missing = bundle - items.keys()
        require(not missing, "已关闭交付缺件 " + "、".join(sorted(missing)))
        current = load(plan)
        require(
            load(delivery) == closed
            and current.get("base") == closed["base"]
            and scope(w, current) == closed["plan"] == w["approval"]["version"],
            "已关闭计划、设计或当前交付版本与批准不符 " + plan,
        )
        if current.get("design_change"):
            decision = ".aidev/architecture/decisions/" + key + ".md"
            require(
                decision in items
                and hashlib.sha256(safe(decision).read_bytes()).hexdigest()
                == w["architecture"]["manifest"].get(decision),
                "架构决策缺失或被改写 " + decision,
            )

    for w in jobs.values():
        for version in [*w.get("superseded", []), w.get("closed")]:
            if version:
                for k in ("report", "evidence"):
                    signed[version[k]] = version[k + "_digest"]
    proposals = {}
    for proposal in meta.get("care", {}).get("proposals", {}).values():
        for path, blob in proposal["files"].items():
            proposals.setdefault(path, set()).add(blob)
    for name, kind in items.items():
        if kind != "conditional" or not DYNAMIC.fullmatch(name):
            continue
        parts = name.split("/")
        if parts[1] == "knowledge" or name.startswith(".aidev/reports/maintenance/"):
            blob = (
                process("hash-object", "--stdin", raw=safe(name).read_bytes())
                .stdout.decode()
                .strip()
            )
            require(blob in proposals.get(name, ()), "维护资料与已登记提案不符 " + name)
        elif parts[1] == "changes" and len(parts) == 4:
            w = jobs.get(parts[2])
            require(w, "缺少协调记录 " + name)
            if parts[-1] == "plan.json":
                plan = load(name)
                require(
                    plan.get("id") == w["id"] and plan.get("key") == parts[2],
                    "计划身份不符 " + name,
                )
            if parts[-1] == "delivery.json":
                versions = [x for x in [w.get("closed"), *w.get("superseded", [])] if x]
                record = load(name)
                require(
                    record in versions
                    and record.get("report") in items
                    and record.get("evidence") in items,
                    "交付缺少关联版本或材料 " + name,
                )
        elif parts[1] in ("changes", "reports"):
            require(
                name in signed
                and digest(load(name) if name.endswith(".json") else text(name))
                == signed[name],
                "未登记或已改写的历史证据 " + name,
            )
        elif parts[1] in ("specs", "architecture"):
            if parts[1] == "architecture":
                w = jobs.get(parts[-1][:-3])
                require(
                    w
                    and w.get("frozen", {}).get("design_change")
                    and w.get("proposal")
                    and w.get("approval", {}).get("version") == w["proposal"],
                    "架构决策没有匹配的获批设计 " + name,
                )
            require(
                any(
                    filled(line) and not line.lstrip().startswith("#")
                    for line in text(name).splitlines()
                ),
                "正式资料缺少正文 " + name,
            )
