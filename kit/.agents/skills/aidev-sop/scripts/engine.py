"""Facts, authorization and evidence. Only the skill's routes table chooses the next operation."""

import re
import uuid
from datetime import datetime, timezone, timedelta
import verify
import governance
import reports
from common import (
    REF,
    A,
    LOCAL,
    git,
    oid,
    process,
    require,
    filled,
    load,
    safe,
    save,
    now,
    digest,
    snapshot,
    branch,
    target,
    remote,
)

HOME = A / "changes"
TITLES = re.compile(r'[\x00-\x1f<>:"/\\|?*#\[\]]')


def workdir(w):
    key = w["key"]
    require(re.fullmatch(r"\d{8}-.+", key) and not TITLES.search(key), "非法需求路径")
    return safe(HOME / key)


def plan(w):
    p = load(workdir(w) / "plan.json")
    require(
        all(p.get(k) == w[k] for k in ("id", "key", "base")),
        "身份、目录或基线与原工作不一致",
    )
    return p


def scope(w, p):
    # All terms in plan, including extension fields, are normative. Only typed presentation fields are excluded.
    body = {
        k: v for k, v in p.items() if k not in ("base", "implementer", "presentation")
    }
    doc = workdir(w) / "design.md"
    if doc.exists():
        body["design_document"] = safe(doc).read_text(encoding="utf-8-sig").rstrip("\n")
    return digest(body)


def validate(c, p):
    require(p["kind"] in ("feature", "fix", "refactor", "docs"), "需求类型无效")
    for f in ["goal", "rollback", "risk"]:
        require(filled(p.get(f)), "缺少 " + f)
    for f in ["non_goals", "modules", "scope", "criteria", "tasks", "specs"]:
        require(
            isinstance(p.get(f), list) and (p[f] or f == "specs"), "需提供数组 " + f
        )
    for f in ["non_goals", "modules", "scope", "specs"]:
        require(all(filled(x) for x in p[f]), "数组为空 " + f)
    require(
        set(p["modules"]) <= set(c["modules"]) and type(p["design_change"]) is bool,
        "模块或设计声明缺失",
    )
    require(
        all(
            not x.startswith("/") and ".." not in x.split("/") and "\\" not in x
            for x in p["scope"]
        ),
        "scope 仅支持仓库相对路径",
    )
    require(not p["design_change"] or p["kind"] != "docs", "不能用文档路径替代设计变更")
    require(
        not (p["design_change"] or p["kind"] == "feature") or p["specs"],
        "新增行为或设计变更需声明正式规格",
    )
    for k in ("criteria", "tasks"):
        ids = set()
        for row in p[k]:
            require(
                filled(row.get("id"))
                and filled(row.get("text"))
                and row["id"] not in ids,
                "任务或验收判据需提供唯一 id、text",
            )
            if k == "criteria" and p["kind"] != "docs":
                require(
                    row.get("check") in c["checks"]
                    and filled(row.get("case"))
                    and filled(row.get("test_file")),
                    "判据需绑定实际 check / case / test_file",
                )
                safe(row["test_file"])
                require(type(row.get("red", False)) is bool, "red 必须为布尔值")
            if k == "tasks":
                require(isinstance(row.get("depends", []), list), "任务依赖必须为列表")
                require(
                    set(row.get("depends", [])) <= ids,
                    "按依赖顺序拆解任务，不能有循环依赖",
                )
            ids.add(row["id"])


def leasefile(w):
    require(re.fullmatch("[0-9a-f]{32}", w["id"]), "非法工作身份")
    return LOCAL / (w["id"] + ".json")


def _local_claim(w):
    """The previous holder's private checkout, even after its lease expired."""
    f = safe(leasefile(w))
    claim = w.get("claim") or {}
    return bool(claim and f.is_file() and load(f).get("nonce") == claim["nonce"])


def holds(w, actor):
    claim = w.get("claim") or {}
    return (
        claim.get("actor") == actor
        and claim.get("until", "") > now()
        and _local_claim(w)
    )


def acquire(c, w, actor, rotate=False):
    old = w.get("claim") or {}
    if holds(w, actor) and not rotate:
        return old
    require(
        not old or old["until"] <= now() or holds(w, actor),
        "已有其他会话认领。等待释放，不能覆盖原现场",
    )
    w["epoch"] = w.get("epoch", 0) + 1
    minutes = int(c.get("lease_minutes", 120))
    require(0 < minutes <= 1440, "认领时长应介于1到1440分钟")
    claim = dict(
        nonce=uuid.uuid4().hex,
        actor=actor,
        epoch=w["epoch"],
        until=(datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(
            timespec="microseconds"
        ),
    )
    w["claim"] = claim
    save(leasefile(w), claim)
    return claim


def find(m, key):
    require(key, "需要明确需求标识")
    selected = [v for v in m["work"].values() if key in (v["id"], v["key"])]
    require(len(selected) == 1, "无法唯一定位需求，按 status 返回的稳定 id 核对")
    return selected[0]


def keyname(c, title):
    require(
        filled(title)
        and re.fullmatch(r"[\w-]+", title)
        and not TITLES.search(title)
        and title == title.strip(" .")
        and len(title.encode()) <= 120,
        "使用短中文需求描述，不能含路径符或尾部空格",
    )
    tz = c.get("timezone", "+08:00")
    try:
        zone = datetime.fromisoformat("2000-01-01T00:00:00" + tz).tzinfo
    except ValueError:
        from zoneinfo import ZoneInfo

        zone = ZoneInfo(tz)
    return datetime.now(zone).strftime("%Y%m%d-") + title


CREATE_INTENT = LOCAL / "pending-new.json"


def pending_new(c, m):
    """Local draft only. Never use a local file as evidence of approval or of a shared write."""
    file = safe(CREATE_INTENT)
    if not file.is_file():
        return None
    pending = load(file)
    require(
        pending.get("project_id") == c["project_id"]
        and pending["target"] == c["target"],
        "未决新建意图来自另一项目或目标",
    )
    ident = pending["id"]
    require(re.fullmatch("[0-9a-f]{32}", ident), "未决工作标识非法")
    if ident in m["work"]:
        require(m["work"][ident]["key"] == pending["key"], "未决新建与共享记录冲突")
        return None
    return pending


def create(c, m, title, data, actor, event=None, recover=False):
    require(
        oid("HEAD") and c["ready"] and (A / "baseline.json").is_file(),
        "先接入并保存基线",
    )
    previous = pending_new(c, m)
    if recover:
        require(previous and previous["id"] == title, "没有对应的新建意图")
        title = previous["title"]
        data = previous["plan"]
        key = previous["key"]
        require(
            key[9:] == title and re.fullmatch(r"\d{8}-[\w-]+", key), "未决标题不一致"
        )
    else:
        require(not previous, "已有未完成的新建操作，先核对 cycle")
        key = keyname(c, title)
    require(
        not any(r["key"].casefold() == key.casefold() for r in m["work"].values())
        and (recover or not (HOME / key).exists()),
        "同日同名，先查重或增加语义限定词",
    )
    base = target(c)
    require(base and oid("HEAD") == base, "基线不是目标头，请在独立工作树处理")
    ident = previous["id"] if recover else uuid.uuid4().hex
    ref = "aidev/" + ident
    if recover:
        require(
            branch() == ref and previous["base"] == base, "须在原新建分支及正确基线对账"
        )
    else:
        require(not git("status", "--porcelain"), "工作区有改动，保留现场")
    w = dict(
        id=ident,
        key=key,
        base=base,
        branch=ref,
        created=now(),
        owners=[],
        history=[],
        failures={},
        attempts=0,
    )
    if data.get("corrects"):
        original = find(m, data["corrects"])
        require(original.get("correction_required"), "该需求无待纠正的已合入阻断项")
        w["corrects"] = original["id"]
    p = dict(
        kind="feature",
        goal=title,
        non_goals=[],
        risk="",
        rollback="",
        modules=[],
        scope=[],
        specs=[],
        design_change=False,
        criteria=[],
        tasks=[],
    )
    p.update(
        {
            k: v
            for k, v in data.items()
            if k not in ("parallel", "_rev", "_epoch", "_event")
        }
    )
    p.update(id=ident, key=key, base=base)
    if not recover:
        save(
            CREATE_INTENT,
            dict(
                project_id=c["project_id"],
                target=c["target"],
                id=ident,
                key=key,
                base=base,
                plan=p,
                title=title,
                event=digest(event) if event else None,
            ),
        )
        git("switch", "-q", "--no-overwrite-ignore", "-c", ref)
    path = workdir(w) / "plan.json"
    if recover and path.exists():
        require(load(path) == p, "分支草稿已有变更，先保留并核实差异")
    else:
        save(path, p)
    m["work"][ident] = w
    acquire(c, w, actor)
    return dict(
        key=key, id=ident, branch=ref, plan=(workdir(w) / "plan.json").as_posix()
    )


def open_items(m):
    return [
        w
        for w in m["work"].values()
        if not w.get("cancelled")
        and not w.get("closed")
        and not w.get("rejected_landing")
    ]


def ready(w, p):
    return w.get("proposal") == scope(w, p) and w.get("approval", {}).get(
        "version"
    ) == w.get("proposal")


def clear(w, *names):
    for k in names:
        w.pop(k, None)


def record_failure(c, w, operation, reason):
    reason = str(reason)[:550]
    normalized = re.sub(
        r"run-[\w-]+\.log|\b[0-9a-f]{24,64}\b|\d{4}-\d\d-\d\dT[\d:.+Z-]+",
        "<variable>",
        reason,
    )
    fingerprint = digest([operation, normalized])

    attempts = w.setdefault("failures", {})
    attempts[fingerprint] = attempts.get(fingerprint, 0) + 1
    w["attempts"] = w.get("attempts", 0) + 1
    w["last_failure"] = dict(
        action=operation,
        reason=reason,
        root=fingerprint,
        at=now(),
        times=attempts[fingerprint],
    )
    if attempts[fingerprint] > int(c.get("max_retries", 2)) or w["attempts"] >= int(
        c.get("max_repairs", 3)
    ):
        w["pause"] = dict(
            kind="retry",
            reason=reason,
            snapshot=snapshot(),
            wake="新复验依据、输入变化或明确的人类决定",
            at=now(),
        )


def views(m):
    return [
        {
            k: v.get(k)
            for k in (
                "id",
                "key",
                "branch",
                "epoch",
                "checkpoint",
                "pause",
                "last_failure",
            )
        }
        for v in open_items(m)
    ]


def select(c, m, key):
    if key:
        return find(m, key)
    active = open_items(m)
    current = [w for w in active if w["branch"] == branch()]
    if len(current) == 1:
        return current[0]
    if len(active) == 1:
        return active[0]
    if active:
        return None
    selected = [
        w for w in m["work"].values() if w.get("closed") and w["branch"] == branch()
    ]
    return selected[0] if len(selected) == 1 else None


def closed_facts(c, m, w):
    close = w["closed"]
    tip = target(c)
    report = close["rid"]
    marker = any(
        e["rid"] == report and e["state"] in ("shown", "confirmed")
        for e in m["effects"].values()
    )
    marker = marker or bool(m.get("receipts", {}).get(report))
    path = (workdir(w) / "delivery.json").as_posix()
    on_target = (
        tip and not process("cat-file", "-e", tip + ":" + path, fail=False).returncode
    )
    active = w.get("integrated", {}).get("target")
    verify_target = bool(
        tip
        and (on_target or active)
        and tip != active
        and tip != w.get("checked_target")
    )
    return {
        "correct": bool(w.get("correction_required")),
        "integrate": verify_target,
        "report": not marker,
        "unverified": bool(
            tip and w.get("checked_target") == tip and w.get("integration_problem")
        ),
        "settled": bool(active),
        "waiting": True,
    }


def facts(c, m, w, actor):
    f = {}
    if not oid("HEAD"):
        return {"unborn": True}
    if not c.get("ready") or not (A / "baseline.json").is_file():
        return {"bootstrap": True}
    if w is None:
        return {"choose": bool(open_items(m)), "idle": True}
    if w.get("cancelled"):
        return {"cancelled": True}
    if w.get("pause"):
        return {"pause": True}
    if w.get("rejected_landing"):
        return {"correct": bool(w.get("correction_required")), "settled": True}
    if w.get("closed"):
        return closed_facts(c, m, w)
    if w["branch"] != branch():
        return {"restore": True}
    if not holds(w, actor):
        # Another device advanced the very branch already checked out here.
        # Let restore check the worktree and fast-forward before a new claim.
        cp = w.get("checkpoint") or {}
        if (
            cp.get("shared")
            and cp["head"] != oid("HEAD")
            and not process(
                "merge-base", "--is-ancestor", "HEAD", cp["head"], fail=False
            ).returncode
        ):
            return {"restore": True}
        return {"claim": True}
    if not (workdir(w) / "plan.json").is_file():
        return {"recover": True}
    p = plan(w)
    revision = scope(w, p)
    unresolved = reports.pending(m, w)
    f["feedback"] = any(x["state"] == "open" for x in unresolved)
    f["design"] = (
        p.get("design_change") and w.get("design", {}).get("version") != revision
    )
    f["draft"] = not f["design"] and (w.get("proposal") != revision)
    f["approval"] = not ready(w, p)
    red = w.get("red")
    f["red"] = not red
    current = snapshot()
    f["work"] = current != w.get("candidate") or not w.get("tasks")
    f["architecture"] = current != w.get("architecture", {}).get("snapshot")
    f["checks"] = current != w.get("quality", {}).get("snapshot")
    f["resolve"] = bool(unresolved)
    f["review"] = not w.get("review")
    f["acceptance"] = not w.get("acceptance")
    f["delivery"] = True
    return f


def proposal(c, w, p, data, actor):
    validate(c, p)
    version = scope(w, p)
    if p["design_change"]:
        require(w.get("design", {}).get("version") == version, "需要当前设计差量")
    require(not w.get("closed"), "先处理原交付")
    if version != w.get("proposal"):
        if w.get("approval"):
            w["history"].append(dict(previous_approval=w["approval"], at=now()))
        clear(
            w,
            "approval",
            "red",
            "candidate",
            "tasks",
            "architecture",
            "quality",
            "review",
            "acceptance",
        )
        if w.get("proposal"):
            w["history"].append(
                {"superseded_plan": w.get("frozen"), "version": w["proposal"]}
            )
        w.update(proposal=version, frozen=p)
        w["history"].append(dict(at=now(), actor=actor, proposal=version))
    return dict(
        version=version,
        plan=p,
        design=w.get("design"),
        notice="展示拟批准内容和版本。已有确认不重复请求，禁止代批",
    )


def revoke(w):
    if w.get("closed"):
        w.setdefault("superseded", []).append(w.pop("closed"))
    clear(w, "candidate", "tasks", "architecture", "quality", "review", "acceptance")


def link(w):
    return digest(
        {
            k: w.get(k)
            for k in (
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
        }
    )


def evidence(w, p):
    require(ready(w, p), "批准版本无效")
    require(w.get("red") and w.get("candidate") == snapshot(), "快照已变化")
    require(
        w["architecture"]["snapshot"] == w["quality"]["snapshot"] == w["candidate"],
        "架构与检查不匹配",
    )
    require(
        w["review"]["quality"] == digest(w["quality"])
        and w["acceptance"]["review"] == digest(w["review"]),
        "复核或验收失效",
    )
    require(
        w["acceptance"]["passed"]
        and len(w["acceptance"]["items"]) == len(p["criteria"]),
        "验收项缺失",
    )


def accept(w, p, data):
    items = data.get("items")
    require(
        isinstance(items, list) and all(type(i) is dict for i in items),
        "必须按判据提供结构化观察，纯文字不能放行",
    )
    by = {x["id"]: x for x in items}
    require(
        len(items) == len(by) == len(p["criteria"])
        and set(by) == {x["id"] for x in p["criteria"]},
        "验收判据不完整或重复",
    )
    good = True
    bindings = {}
    for crit in p["criteria"]:
        x = by[crit["id"]]
        valid = (
            x.get("status") == "passed"
            and all(filled(x.get(k)) for k in ("actual", "evidence"))
            and x.get("consistent") is True
            and crit["id"] in w["quality"]["result"]["passed"]
        )
        # Conflict markers only veto. No positive status is inferred from free text.
        if re.search(
            "不通过|未通过|未验证|失败|仍能导出|未核实|未执行|无法验证|矛盾|\\b(?:failed|unverified|not passed)\\b",
            str(x.get("actual", "")) + "\n" + str(x.get("evidence", "")),
            re.I,
        ):
            valid = False
        if re.search(
            r"未知|未确认|无法确认|无法复现|不一致|待验证|待核实|证据不足|不符合|仍可导出|跳过|没有执行|\b(?:fail|failure|unconfirmed|not verified|unknown|skipped|not run|pending|inconsistent)\b",
            str(x.get("actual", "")) + "\n" + str(x.get("evidence", "")),
            re.I,
        ):
            valid = False
        if p["kind"] != "docs":
            checks = w["quality"]["result"].get("checks")
            if checks is not None:
                run = checks.get(crit["check"], {})
                observed = run.get("report", {})
                name = crit["case"]
                valid = (
                    valid
                    and name in observed.get("passed", [])
                    and name in x["evidence"]
                    and observed.get("files", {}).get(name) == crit["test_file"]
                )
                bindings[crit["id"]] = dict(
                    case=name,
                    check=crit["check"],
                    test_file=crit["test_file"],
                    log=run.get("log_digest"),
                    snapshot=w["quality"].get("snapshot"),
                )
        if not valid:
            good = False
    require(good, "有失败、未核实或相互冲突的观察，保留记录并复验")
    return dict(
        at=now(),
        passed=True,
        items=items,
        bindings=bindings,
        review=digest(w["review"]),
    )


def immutable(path, content):
    f = safe(path)
    if f.exists():
        require(
            (
                f.read_text(encoding="utf-8") == content
                if isinstance(content, str)
                else load(f) == content
            ),
            "拒绝覆盖已有结果 " + str(path),
        )
    else:
        save(f, content)


def close(c, m, w, p, d):
    evidence(w, p)
    require(not reports.pending(m, w), "尚有阻断意见")
    require(
        all(filled(d.get(k)) for k in ("summary", "risks", "lessons")),
        "需提交 summary、risks 和 lessons",
    )
    governance.validate_review(c, w, w["review"].get("controls", {}))
    content = reports.body(w, p, d["summary"], d["risks"], d["lessons"])
    proof = governance.proof(c, w)
    content += "\n## 适用的工程规范与复核边界\n\n"
    for name, ids in governance.for_action("close").items():
        content += "- `" + name + "` · " + "、".join(ids) + "\n"
    content += (
        "\n受审文件摘要 `"
        + proof["fingerprint"]
        + "`。条款清单仅标明适用依据，各项结论以实际观察为准。\n"
    )
    content += (
        "\n待单独核实或补齐的能力 · " + "、".join(proof["external_gaps"]) + "。\n"
    )
    for code, results in proof["observed"].items():
        summary = "、".join(
            name
            + " "
            + {"passed": "通过", "not_run": "本轮未执行", "debt": "存在存量例外"}[state]
            for name, state in results.items()
        )
        content += f"\n- {code} 关联检查 · {summary}\n"
    for code, item in w["review"].get("controls", {}).items():
        content += (
            f"\n- {code} 复核 · "
            + "、".join(item["paths"])
            + " · "
            + item["finding"]
            + "\n"
        )
    rid, r = reports.initial(m, "delivery", w, content, d["summary"])
    path = A / "reports/delivery" / w["key"] / ("v%d.md" % r["version"])
    r["path"] = path.as_posix()
    r["criteria"] = [x["id"] for x in p["criteria"]]
    bundle = {
        k: w[k]
        for k in (
            "proposal",
            "approval",
            "red",
            "tasks",
            "architecture",
            "quality",
            "review",
            "acceptance",
        )
    }
    bundle["governance"] = proof
    file = workdir(w) / "evidence" / ("v%d.json" % r["version"])
    out = dict(
        id=w["id"],
        key=w["key"],
        base=p["base"],
        version=r["version"],
        snapshot=w["candidate"],
        plan=w["proposal"],
        chain=link(w),
        rid=rid,
        report=r["path"],
        report_digest=r["content"],
        evidence=file.as_posix(),
        evidence_digest=digest(bundle),
        lessons=d["lessons"],
        risks=d["risks"],
    )
    immutable(path, content)
    immutable(file, bundle)
    save(workdir(w) / "delivery.json", out)
    w["closed"] = out
    clear(w, "checked_target")
    return dict(closed=out, integrated=False, report=content)


def recovery_level(c, w):
    """Describe the newest recoverable workspace using only locally visible refs.

    Write paths refresh before evaluating this. A prior shared checkpoint is
    evidence of history, never permission to overwrite a newer local-only one.
    """
    name = w["branch"]
    cp = w.get("checkpoint") or {}
    head = oid("refs/heads/" + name)
    expected = cp.get("head")
    if cp.get("clean") is False and not _local_claim(w):
        return "diverged"
    upstream = remote(c)
    if upstream:
        tracked = oid("refs/remotes/" + upstream + "/" + name)
        published = cp if cp.get("shared") else w.get("last_shared", {})
        if (tracked or None) != published.get("head"):
            return "diverged"
    if head and branch() == name and git("status", "--porcelain"):
        return "working"
    if upstream and cp.get("shared") and cp.get("clean") and expected:
        if (
            not head
            or head == expected
            or not process(
                "merge-base", "--is-ancestor", head, expected, fail=False
            ).returncode
        ):
            return "shared_verified"
    if not head or (
        expected
        and expected != head
        and process(
            "merge-base", "--is-ancestor", expected, head, fail=False
        ).returncode
    ):
        return "diverged"
    return "local_saved"


def restore(c, w):
    name = w["branch"]
    require(
        name == "aidev/" + w["id"] and re.fullmatch("[0-9a-f]{32}", w["id"]),
        "工作身份与分支不相符",
    )
    head = oid("refs/heads/" + name)
    ref = "refs/remotes/" + remote(c) + "/" + name if remote(c) else ""
    cp = w.get("checkpoint") or {}
    require(not git("status", "--porcelain"), "先在独立工作树恢复，禁止覆盖当前改动")
    level = recovery_level(c, w)
    require(level != "diverged", "共享断点缺失或分支不一致，先在原工作区核对并恢复")
    if not head:
        require(
            ref and oid(ref) and cp.get("shared") and oid(ref) == cp["head"],
            "没有可回读的共享断点，请保留现场",
        )
        git("switch", "-q", "--no-overwrite-ignore", "--track", "-c", name, ref)
    else:
        git("switch", "-q", "--no-overwrite-ignore", name)
        if level == "shared_verified" and cp["head"] != head:
            require(
                oid(ref) == cp["head"]
                and not process(
                    "merge-base", "--is-ancestor", head, cp["head"], fail=False
                ).returncode,
                "分支不一致，先隔离并对账",
            )
            git("merge", "--ff-only", "--no-overwrite-ignore", ref)
    return dict(branch=name, head=oid("HEAD"), need_claim=True)


def act(c, m, w, a, d, actor, expected):
    if a == "restore":
        return restore(c, w)
    if a == "claim":
        require(branch() == w["branch"], "请先 restore 任务")
        plan(w)
        require(
            recovery_level(c, w) != "diverged", "断点不一致或有未同步改动，先核实原现场"
        )
        cp = w.get("checkpoint") or {}
        if cp.get("head"):
            require(
                not process(
                    "merge-base", "--is-ancestor", cp["head"], "HEAD", fail=False
                ).returncode,
                "共享断点较新，先核对并恢复",
            )
        return dict(claim=acquire(c, w, actor))
    require(holds(w, actor), "持有人、有效期或本地写入令牌无效，先确认并 claim")
    require(branch() == w["branch"], "需要在此任务分支操作")
    if a == "renew":
        claim = w["claim"]
        claim["until"] = (
            datetime.now(timezone.utc)
            + timedelta(minutes=int(c.get("lease_minutes", 120)))
        ).isoformat(timespec="microseconds")
        return dict(renewed=True, until=claim["until"], epoch=w["epoch"])
    if a in ("checkpoint", "release", "sync"):
        cp = {
            "head": oid("HEAD"),
            "at": now(),
            "note": d.get("note", w.get("checkpoint", {}).get("note", "")),
            "shared": False,
            "clean": not git("status", "--porcelain"),
        }
        if a == "sync":
            name = remote(c)
            require(
                name and cp["clean"], "共享断点需 coord_remote 和已提交的干净工作树"
            )
            b = w["branch"]
            ref = "refs/heads/" + b
            from common import validate_remote

            validate_remote(name)
            require(
                holds(w, actor)
                and git("ls-remote", name, REF).split()[:1] == [oid(REF)],
                "认领或远端协调版本已改变",
            )
            require(
                not w.get("pause") and not w.get("cancelled"),
                "已暂停或已取消，不能发布",
            )
            git("push", name, cp["head"] + ":" + ref)
            require(
                git("ls-remote", "--refs", name, ref).split() == [cp["head"], ref],
                "远端断点未核实",
            )
            require(
                holds(w, actor)
                and cp["head"] == oid("HEAD")
                and not git("status", "--porcelain"),
                "同步时现场已改变，先对账",
            )
            cp["shared"] = True
            w["last_shared"] = dict(cp)
        else:
            last = w.get("checkpoint", {})
            cp["shared"] = bool(
                last.get("shared")
                and last["head"] == cp["head"]
                and cp["clean"]
                and recovery_level(c, w) == "shared_verified"
            )
        if a == "release":
            require(cp["clean"], "释放前先保存业务分支，不要丢失未提交内容")
            require(
                type(d.get("cross_machine", False)) is bool, "cross_machine 需要布尔值"
            )
            if d.get("cross_machine"):
                require(cp["shared"], "跨机交接需先 sync 并核实任务分支")
                name = remote(c)
                ref = "refs/heads/" + w["branch"]
                from common import validate_remote

                validate_remote(name)
                require(
                    git("ls-remote", "--refs", name, ref).split() == [cp["head"], ref]
                    and git("ls-remote", "--refs", name, REF).split() == [oid(REF), REF]
                    and holds(w, actor)
                    and cp["head"] == oid("HEAD")
                    and not git("status", "--porcelain"),
                    "跨机交接时远端断点、协调版本、认领或工作区已改变，先对账",
                )
            w["claim"] = None
        w["checkpoint"] = cp
        return dict(checkpoint=cp, paused=bool(w.get("pause")))
    if a == "pause":
        require(
            not w.get("pause")
            and d.get("kind") in ("user", "environment")
            and filled(d.get("reason"))
            and filled(d.get("wake")),
            "需要明确暂停类型、原因和解除条件，不覆盖已有阻塞",
        )
        w["pause"] = dict(kind=d["kind"], reason=d["reason"], wake=d["wake"], at=now())
        return dict(pause=w["pause"])
    if a == "unblock":
        prev = w.get("pause")
        require(
            prev and filled(d.get("proof")) and d.get("kind") == prev["kind"],
            "解除条件或依据缺失",
        )
        if prev["kind"] == "user":
            require(
                d.get("human") is True and filled(d.get("source")),
                "用户暂停必须得到明确恢复授权",
            )
        if prev["kind"] == "environment":
            require(
                filled(d.get("check")) and d.get("result") == "passed",
                "需提供恢复后的实际检查、结果和依据",
            )
        if prev["kind"] == "retry":
            require(
                prev["snapshot"] != snapshot()
                or (
                    filled(d.get("new_evidence"))
                    and not any(
                        entry.get("evidence", {}).get("new_evidence")
                        == d["new_evidence"]
                        for entry in w["history"]
                        if "unblocked" in entry
                    )
                ),
                "未看见新的修复或验证依据",
            )
        w["history"].append(dict(at=now(), unblocked=w.pop("pause"), evidence=d))
        w["attempts"] = 0
        w["failures"] = {}
        return dict(unblocked=True)
    if a == "cancel":
        require(
            not w.get("closed") and filled(d.get("source")),
            "未关闭工作需要撤销指令来源",
        )
        w["cancelled"] = d
        w["history"].append(dict(cancelled=d, at=now()))
        clear(
            w,
            "approval",
            "red",
            "candidate",
            "tasks",
            "architecture",
            "quality",
            "review",
            "acceptance",
        )
        return dict(cancelled=True)
    if a == "reopen":
        require(
            (w.get("cancelled") or w.get("closed"))
            and not w.get("integrated")
            and filled(d.get("source")),
            "需要明确重开理由，已生效工作应另行纠正",
        )
        w["history"].append(dict(reopen=d, at=now()))
        clear(w, "cancelled")
        revoke(w)
        return dict(reopened=True)
    require(
        not w.get("cancelled") and not w.get("pause") and not w.get("closed"),
        "当前需求不可写",
    )
    p = plan(w)
    if a == "design":
        require(
            p.get("design_change")
            and all(
                filled(d.get(k)) for k in ("impact", "options", "rollback", "decision")
            ),
            "需提交影响、备选、回退及待决定目标",
        )
        save(
            workdir(w) / "design.md",
            "\n\n".join(
                [
                    "# 待批准设计差量",
                    *(
                        "## " + k + "\n" + d[k]
                        for k in ("impact", "options", "decision", "rollback")
                    ),
                ]
            )
            + "\n",
        )
        w["design"] = dict(
            version=scope(w, p),
            **{k: d[k] for k in ("impact", "options", "decision", "rollback")},
        )
        return dict(design=w["design"])
    if a == "propose":
        return proposal(c, w, p, d, actor)
    if a == "approve":
        require(
            expected == "approve"
            and scope(w, p) == d.get("version") == w.get("proposal")
            and d.get("human") is True,
            "需针对已展示的准确版本确认",
        )
        require(
            filled(d.get("source"))
            and filled(d.get("by"))
            and isinstance(d.get("reply"), str)
            and bool(d["reply"].strip())
            and d.get("decision") == "approve"
            and actor != d["by"],
            "需要真实人的身份、回复和出处，禁止自批",
        )
        require(
            not re.search(
                r"不同意|拒绝|不要实施|不批准|不允许|未同意|暂缓|先别|不认可|reject|decline|\b(?:no|not approved|do not proceed)\b",
                str(d.get("reply", "")),
                re.I,
            ),
            "决策与回复不一致",
        )
        require(
            re.search(
                r"同意|确认|认可|允许实施|批准|按此实施|可以实施|通过方案|^可以[。！! ]*$|^继续[吧。！! ]*$|\b(?:yes|approve[d]?|go ahead|proceed|agree[d]?|ok)\b",
                d["reply"],
                re.I,
            )
            and not re.search(
                r"[?？]|不确认|不通过|不同意|未批准|待确认|暂停|先不|先不要|不可以|暂不|没同意|\b(?:maybe|pending|not yet|wait|don't)\b",
                d["reply"],
                re.I,
            ),
            "回复不含明确肯定决定或存在歧义，禁止代批",
        )
        if d.get("simulation") is True:
            require(
                c["provider"] == "git" and not remote(c),
                "模拟确认仅限隔离本机纯 Git 仓库",
            )
        w["approval"] = dict(
            version=w["proposal"],
            by=d["by"],
            source=d["source"],
            decision=d["decision"],
            reply=d.get("reply"),
            at=now(),
            kind="simulation"
            if d.get("simulation") is True
            else "recorded-human-statement",
        )
        return dict(approval=w["approval"])
    if a == "triage":
        item = m["issues"][d["id"]]
        require(
            item["work"] == w["id"]
            and item["state"] == "open"
            and filled(d.get("plan")),
            "需要对应的未分派意见和处理计划",
        )
        item.update(state="assigned", plan=d["plan"], assigned_at=now(), owner=actor)
        revoke(w)
        return dict(issue=item)
    require(ready(w, p), "需先确认有效方案")
    require(target(c) == w["base"], "权威目标已前移，需先核实 rebase-plan")
    if a == "red" and expected != "red":
        require(
            filled(d.get("reason")) and filled(d.get("proof")),
            "改变测试须给理由和审查依据并重建原反例",
        )
        w["history"].append(dict(prior_red=w.get("red"), change=d, at=now()))
        revoke(w)
    elif a not in ("implement",):
        require(expected == a, "按当前待办先处理 " + expected)
    if a == "red":
        red = verify.freeze(c, p)
        if w.get("red"):
            require(
                set(w["red"].get("failed", [])) <= set(red.get("failed", [])),
                "不能移除原始失败断言",
            )
            previous = w["red"]
            preserved = list(previous.get("preserved", []))
            if previous.get("files") != red.get("files"):
                preserved.append(
                    {k: v for k, v in previous.items() if k != "preserved"}
                )
            if preserved:
                red["preserved"] = preserved
        w["red"] = red
        return dict(red=red)
    if a == "implement":
        require(
            w.get("red")
            and not any(i["state"] == "open" for i in reports.pending(m, w)),
            "先固定反例和分派反馈",
        )
        tasks = d.get("tasks", {})
        require(
            isinstance(tasks, dict)
            and set(tasks) == {t["id"] for t in p["tasks"]}
            and all(filled(x) for x in tasks.values()),
            "tasks 要用任务 id 对应实现和核实依据",
        )
        require(
            all(filled(d.get(k)) for k in ("summary", "risks", "lessons")),
            "需提交 summary、risks、lessons",
        )
        revoke(w)
        w.update(
            candidate=snapshot(),
            tasks=tasks,
            summary={k: d[k] for k in ("summary", "risks", "lessons")},
        )
        if actor not in w["owners"]:
            w["owners"].append(actor)
        return dict(candidate=w["candidate"])
    require(w.get("candidate") == snapshot(), "实际候选已变化，需回到实现")
    if a == "architecture":
        proof = verify.architecture(c, p, d)
        from gates import manifest

        w["architecture"] = dict(
            **proof,
            snapshot=w["candidate"],
            record=d,
            manifest=manifest(proof["paths"]),
        )
        return dict(paths=proof["paths"], snapshot=w["candidate"])
    if a == "verify":
        result = verify.run(
            c,
            p,
            w["red"],
            consumer_checks=w["architecture"]["record"].get("consumer_checks", []),
        )
        require(snapshot() == w["candidate"], "核实期间候选发生变化")
        w["quality"] = dict(snapshot=w["candidate"], at=now(), result=result)
        return dict(checks=result.get("checks", {}), passed=result["passed"])
    if a == "resolve":
        i = m["issues"][d["id"]]
        require(
            i["work"] == w["id"]
            and i["state"] == "assigned"
            and filled(d.get("proof"))
            and filled(d.get("fix")),
            "需要匹配意见、处理和复验依据",
        )
        require(w["quality"]["at"] > i["assigned_at"], "需对本项重新验证")
        if not d.get("withdrawn"):
            require(
                set(i.get("criteria", [])) <= set(w["quality"]["result"]["passed"]),
                "原问题关联判据尚未全部复验",
            )
        if i["against"] == w["candidate"]:
            require(
                d.get("withdrawn") is True and filled(d.get("source")),
                "相同实现不能覆盖拒绝，需有明确撤销依据",
            )
        i.update(
            state="resolved",
            resolution=d,
            at_resolved=now(),
            verified=digest(w["quality"]),
        )
        return dict(resolved=i["id"], remaining=reports.pending(m, w))
    if a == "review":
        require(
            type(d.get("approved")) is bool and filled(d.get("findings")),
            "需明确复核结论与实际发现",
        )
        mode = d.get("mode", "self")
        require(mode in ("independent", "self"), "复核方式无效")
        review = dict(
            at=now(),
            approved=d["approved"],
            mode=mode,
            findings=d["findings"],
            quality=digest(w["quality"]),
            actor=actor,
        )
        if mode == "independent":
            import forge

            require(not git("status", "--porcelain"), "独立复核前请保存并同步实现提交")
            review["actor"] = d["reviewer"]
            review["proof"] = forge.independent(
                c,
                d["proof"],
                d["reviewer"],
                w["owners"],
                oid("HEAD"),
                expected_base=p["base"],
            )
        if review["approved"]:
            require(
                c["review"] == "self" or mode == "independent",
                "当前策略要求真实独立复核",
            )
            if c.get("standard_reviews") or "controls" in d:
                review["controls"] = governance.validate_review(
                    c, w, d.get("controls", {})
                )
            w["review"] = review
        else:
            reports.issue(m, w, d["findings"], actor, "review-" + digest(review))
        w["history"].append(dict(review=review))
        return dict(review=review)
    if a == "accept":
        w["acceptance"] = accept(w, p, d)
        return dict(verification=w["acceptance"])
    if a == "close":
        require(target(c) == w["base"], "目标已前移，请核对并执行 rebase-plan 后复验")
        return close(c, m, w, p, w["summary"])
    raise ValueError("无法执行的工作动作 " + a)
