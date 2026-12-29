"""Single client entry point. The current coding agent owns the conversation and the work."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# Make read-only status work with a plain Python interpreter and with -I.
# Disable cache writes before loading *any* project module.
sys.dont_write_bytecode = True
# The stand-alone CI policy is deliberately kept outside the Skill.
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / ".aidev"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import care  # noqa: E402
import dispatcher  # noqa: E402
import engine  # noqa: E402
import gates  # noqa: E402
import governance  # noqa: E402
import reports  # noqa: E402
import verify  # noqa: E402
from common import (  # noqa: E402
    A,
    REF,
    branch,
    commit_state,
    decode,
    digest,
    filled,
    git,
    load,
    mutex,
    now,
    oid,
    read_state,
    refresh,
    remote,
    require,
    safe,
    save,
    target,
)

PURE = {"status", "audit", "reports", "ci", "report"} | care.READ
GLOBAL = {"report-hold", "feedback", "send-intent", "send-result", "receipt"}
AUTOMATIC = {"verify", "close"}


def checked(book, action):
    return any(
        row["action"] == action and row["on_error"] == "bounded-repair"
        for row in book["routes"]
    )


def settings():
    require(git("rev-parse", "--show-prefix") == "", "请在项目 Git 根目录执行")
    require(branch() != "aidev-meta", "协调引用不可作为工作树运行")
    c = load(A / "project.json")
    require(
        c["schema"] == 6
        and filled(c["project_id"])
        and c["review"] in ("self", "independent"),
        "项目未正确接入工程脚手架",
    )
    require(
        c["skills"] in (".agents/skills", ".aidev/skills")
        and not c["target"].startswith("-")
        and c["target"] != "aidev-meta",
        "入口或目标无效",
    )
    git("check-ref-format", "refs/heads/" + c["target"])
    remote(c)
    return c


def catalog(c):
    root = Path(c["skills"])
    book = load(root / "aidev-sop/references/routes.json")
    entries = book["routes"]
    require(
        book["schema"] == 6
        and len(entries) > 0
        and set(book["autonomous"]) == AUTOMATIC,
        "不受支持的路由表",
    )
    for key in ("when", "priority"):
        require(len({x[key] for x in entries}) == len(entries), "路由优先级或条件重复")
    entries.sort(key=lambda x: x["priority"])
    # A new release must deliberately pin its dispatch contract. There is no
    # second table in code from which to infer priority or reorder an action.
    require(
        digest(book)
        == "1305cf1543cb037d65f634333e69d18b1cbef4a8c091bdbe68e8ed6c92c3ee86",
        "主流程契约偏离受审内容，请恢复整套入口",
    )
    automated = set(book["cycle"]["automatic"])
    require(
        0 < book["cycle"]["limit"] <= 128
        and not automated.intersection(book["cycle"]["stops"]),
        "自动循环必须有界且有明确出口",
    )
    require(
        all(
            row["on_success"] == "recompute" and filled(row["wake"])
            for row in entries
            if row["action"] in automated
        ),
        "自动动作需有明确重算出口",
    )
    names = {book["skill"]}
    actions = {row["action"] for row in entries} | set(book["events"])
    require(
        names == {"aidev-sop"} and set(book["actions"]) == actions, "工程动作契约不完整"
    )
    require(set(care.READ | care.WRITE) <= set(book["events"]), "维护操作缺路由")
    for action, rule in book["actions"].items():
        require(
            rule["lifecycle"] in {"project", "change", "maintenance", "shared"}
            and rule["executor"] in {"script", "host", "human", "agent", "wait"}
            and isinstance(rule["submit"], bool),
            "动作缺少执行策略 " + action,
        )
        if action in automated:
            require(
                rule["executor"] == "script" and not rule["submit"],
                "自动动作不能接收代填结果",
            )
    for ref in {ref for rule in book["actions"].values() for ref in rule["references"]}:
        require(
            ref.startswith("references/")
            and ref.endswith(".md")
            and safe(root / book["skill"] / ref).is_file(),
            "缺失强制规程 " + ref,
        )
    require(
        (root / "aidev-sop/SKILL.md").as_posix()
        in safe("AGENTS.md").read_text(encoding="utf-8-sig"),
        "项目入口不匹配",
    )
    for n in names:
        require(re.fullmatch("aidev-[a-z-]+", n), "非法技能名")
        body = safe(root / n / "SKILL.md").read_text(encoding="utf-8-sig")
        require(
            re.search("^name: *" + n + " *$", body, re.M)
            and re.search("^description: *.+", body, re.M),
            "技能正文无效 " + n,
        )
    for row in entries:
        require(
            filled(row["evidence"])
            and row["on_error"] in ("pause-and-recheck", "bounded-repair")
            and row["on_success"] in ("stop", "recompute"),
            "路由缺少输出或失败出口",
        )
    require(
        {r["action"] for r in entries if r["on_success"] == "stop"}
        >= {"answer", "stop", "wait-target"},
        "无有效终止路径",
    )
    return book


def choose(book, flags):
    for row in book["routes"]:
        if flags.get(row["when"]):
            return row
    raise ValueError("没有可执行路由，禁止猜测或默认为已完成")


def target_checks(c, m):
    tip = target(c)
    return [
        w["id"]
        for w in m["work"].values()
        if (w.get("closed") and engine.closed_facts(c, m, w)["integrate"])
        or gates.rejected_delivery(m, w, tip)
    ]


def status(c, m, book, key, actor, consult=False):
    w = None if consult else engine.select(c, m, key)
    if actor is None:
        # Show the local holder's pending action for an unqualified read only.
        # No write command is entitled to fall back to another actor.
        holder = (w.get("claim") or {}).get("actor") if w else None
        actor = holder if holder and engine.holds(w, holder) else "local"
    flags = {"consult": True} if consult else engine.facts(c, m, w, actor)
    checks = [] if consult else target_checks(c, m)
    if w and w["id"] in checks:
        flags["integrate"] = True
    row = choose(book, flags)
    result = dict(
        phase=row["when"],
        view_actor=actor,
        shared_mode=bool(remote(c)),
        action=row["action"],
        skill=book["skill"],
        reason=row["evidence"],
        revision=m["rev"],
        wake=row["wake"],
        branch=branch(),
        available=engine.views(m),
    )
    result["execution"] = (
        "sop" if result["action"] not in book["autonomous"] else "advance"
    )
    result["skill_file"] = c["skills"] + "/" + book["skill"] + "/SKILL.md"
    result["recovery"] = row["on_error"]
    if consult:
        return result
    if w:
        for k in (
            "id",
            "key",
            "epoch",
            "checkpoint",
            "last_shared",
            "pause",
            "last_failure",
            "proposal",
            "owners",
            "closed",
            "integrated",
            "integration_problem",
            "rejected_landing",
        ):
            if k in w:
                result[k] = w[k]
        result.update(
            working_branch=w["branch"],
            recovery_level=engine.recovery_level(c, w),
            approved=bool(
                w.get("approval")
                and w.get("proposal") == w["approval"]["version"]
                and not flags.get("draft")
                and not flags.get("design")
            ),
            open_issues=reports.pending(m, w, False),
        )
        if w.get("claim"):
            result["holder"] = {k: v for k, v in w["claim"].items() if k != "nonce"}
        if w.get("closed") and branch() == w["branch"]:
            try:
                engine.evidence(w, engine.plan(w))
                gates.match_delivery(m, w)
            except (ValueError, OSError, KeyError) as problem:
                result["local_drift"] = str(problem)
                if not w.get("integrated") and not flags.get("integrate"):
                    result.update(
                        phase="recover",
                        action="reopen",
                        **dispatcher.instructions(c, book, "reopen"),
                        reason="本地交付材料或候选失效，请查明差异并按授权重开",
                    )
    legacy = A / "migration-v5.json"
    if legacy.exists():
        old = load(legacy)
        result["migration"] = {
            k: old.get(k)
            for k in (
                "active",
                "unresolved",
                "branches",
                "knowledge_review",
                "cursor_review",
            )
        }
    interrupted = engine.pending_new(c, m)
    if interrupted:
        result["pending_new"] = {
            k: interrupted[k] for k in ("id", "key", "title", "base")
        }
    result["maintenance"] = care.hint(c, m) if c.get("ready") and oid("HEAD") else {}
    result["followups"] = [
        x["id"] for x in m["issues"].values() if x["state"] in ("open", "assigned")
    ]
    result["inbox"] = [
        r["rid"] for r in reports.overview(m) if not r["read"] or r["issues"]
    ]
    result["coverage"] = (
        "按已同步引用，写前刷新远端" if remote(c) else "本地引用，不保证跨机"
    )
    result["target_checks"] = checks
    result["integration_gaps"] = [
        {
            "id": i["id"],
            "target": i["checked_target"],
            "reason": i["integration_problem"],
        }
        for i in m["work"].values()
        if i.get("integration_problem")
    ]
    result["corrections"] = [
        i["id"] for i in m["work"].values() if i.get("correction_required")
    ]
    return result


def handle(c, m, routes, a, key, d, user, base):
    if a == "status":
        return status(c, m, routes, key, user, d.get("readonly") is True)
    if a == "audit":
        problems = []
        for w in m["work"].values():
            if (
                w.get("closed")
                and w["closed"]["chain"] != engine.link(w)
                and not w.get("correction_required")
            ):
                problems.append(w["key"] + " 关联证据已改变")
        try:
            fixed, controls, items = (
                verify_baseline(c, routes) if c["ready"] else governance.validate(c)
            )
            governance.audit_records(items, m, engine.scope)
            governance_info = dict(
                fingerprint=digest(fixed),
                unchanged_templates=governance.untailored(c),
                controls=controls,
                external_gaps=governance.gaps(c),
                installed=sum(v == "installed" for v in items.values()),
                conditional=sum(v == "conditional" for v in items.values()),
                findings=[],
            )
            if d.get("files") is True:
                governance_info["files"] = items
        except (ValueError, OSError, TypeError, KeyError, AttributeError) as error:
            governance_info = dict(
                findings=[str(error)], external_gaps=["audit_incomplete"]
            )
        return dict(
            governance=governance_info,
            skills=1,
            actions=len(routes["actions"]),
            lifecycles=sorted(
                {item["lifecycle"] for item in routes["actions"].values()} - {"shared"}
            ),
            history_issues=problems,
            ready=c.get("ready") and not governance_info["findings"] and not problems,
            work=len(m["work"]),
            status=status(c, m, routes, key, user),
            note="只读历史核查。当前行为必须在实际目标重放",
        )
    if a == "ci":
        return gates.ci(c, m, base)
    if a == "baseline":
        head = oid("HEAD")
        require(head, "空仓库先在授权下提交最小业务路径，再建基线")
        require(not engine.open_items(m), "活动需求期间不可自行重建放行规则")
        fixed, _, items = governance.validate(c)
        governance.audit_records(items, m, engine.scope)
        care.schedule(c)
        result = verify.baseline(c)
        require(governance.contract(c) == fixed, "运行期间治理资料改变，请重新审查")
        result["governance"] = fixed
        c["ready"] = True
        result.update(
            base=head,
            config=digest(c),
            catalog=digest(routes),
            skills=skill_digest(c, routes),
        )
        save(A / "baseline.json", result)
        save(A / "project.json", c)
        return dict(
            ready=True,
            base=head,
            debt=result.get("debt"),
            next="提交项目基线后核实调度与身份模式",
        )
    if a == "refresh":
        return dict(meta=oid(REF), target=target(c), revision=m["rev"])
    if a == "reports":
        rows = reports.overview(m, int(c.get("archive_days", 180)))
        return dict(
            reports=rows,
            active=[r["rid"] for r in rows if not r["archived"]],
            archived=[r["rid"] for r in rows if r["archived"]],
            log_review=reports.log_review(int(c.get("log_review_days", 30))),
            issues=list(m["issues"].values()),
        )
    if a == "report":
        rid = d.get("rid") or engine.find(m, key)["closed"]["rid"]
        report = m["reports"][rid]
        if "body" in report:
            return dict(rid=rid, report=report)
        path = safe(report["path"])
        if path.is_file():
            body = path.read_text(encoding="utf-8-sig")
        else:
            ref = m["work"][report["work"]]["branch"]
            head = oid("refs/heads/" + ref) or oid(
                "refs/remotes/" + remote(c) + "/" + ref
            )
            require(head, "需要已同步的交付记录")
            body = git("show", head + ":" + report["path"]) + "\n"
        require(digest(body) == report["content"], "报告摘要不一致")
        return dict(rid=rid, body=body)
    if a in GLOBAL:
        w = None
        if a == "feedback":
            item = m["reports"][d["rid"]]
            w = m["work"].get(item.get("work"))
            if (
                w
                and w.get("closed")
                and not w.get("integrated")
                and engine.closed_facts(c, m, w)["integrate"]
            ):
                integrate(c, m, w)
        result = reports.action(m, a, d, user)
        if w and w.get("rejected_landing") and reports.pending(m, w):
            w["correction_required"] = True
        return result
    if a == "resolve-comment":
        i = m["issues"][d["id"]]
        require(
            (not i["blocking"] or not i.get("work"))
            and i["state"] == "open"
            and filled(d.get("proof"))
            and filled(d.get("fix")),
            "普通意见或维护反馈须提供处置与实际复验依据",
        )
        i.update(state="resolved", resolution=d, at_resolved=now())
        return dict(resolved=i["id"])
    if a in care.READ | care.WRITE:
        if a == "care-scan":
            missing = target_checks(c, m)
            require(not missing, "先核实目标变化 integrate " + str(missing))
        return care.dispatch(c, m, a, key, d, user)
    w = engine.find(m, key)
    if a == "integrate":
        return integrate(c, m, w)
    require(
        not w.get("rejected_landing") or a in ("release", "checkpoint", "unblock"),
        "主线出现已退回的交付清单，须通过独立纠正任务处理",
    )
    phase = choose(routes, engine.facts(c, m, w, user))
    if a == "close" and w.get("corrects"):
        original = engine.find(m, w["corrects"])
        require(
            all(
                i.get("correction") == w["id"]
                and i.get("correction_candidate") == w.get("candidate")
                and filled(i.get("verification"))
                for i in reports.pending(m, original)
            ),
            "纠正必须逐项关联原意见和新复验",
        )
    if a == "rebase-plan":
        require(
            engine.holds(w, user)
            and not w.get("integrated")
            and not w.get("pause")
            and not w.get("cancelled")
            and branch() == w["branch"],
            "需持有工作且未生效",
        )
        tip = target(c)
        p = engine.plan(w)
        require(
            tip
            and tip != w["base"]
            and not process_status("merge-base", "--is-ancestor", tip, "HEAD")
            and filled(d.get("proof")),
            "先同步并核对新目标基线",
        )
        w["history"].append(dict(old_base=w["base"], proof=d["proof"]))
        engine.revoke(w)
        engine.clear(w, "red")
        p["base"] = w["base"] = tip
        save(engine.workdir(w) / "plan.json", p)
        return dict(base=tip, approval_valid=engine.ready(w, p))
    if a == "link-correction":
        prior = engine.find(m, w["corrects"])
        i = m["issues"][d["id"]]
        require(
            engine.holds(w, user)
            and i["work"] == prior["id"]
            and i in reports.pending(m, prior)
            and not w.get("pause")
            and not w.get("closed")
            and branch() == w["branch"]
            and not w.get("integrated")
            and w.get("acceptance")
            and filled(d.get("proof")),
            "需要原反馈及已复验的纠正任务，合入后方可关闭",
        )
        engine.evidence(w, engine.plan(w))
        i.update(
            correction=w["id"],
            verification=d["proof"],
            correction_candidate=w["candidate"],
        )
        return dict(linked=i["id"])
    return engine.act(c, m, w, a, d, user, phase["action"])


def integrate(c, m, w):
    output = gates.integrate(c, m, w)
    if not output.get("duplicate"):
        result = reports.integration(m, w, output)
        if result:
            output["rid"] = result
    return output


def process_status(*args):
    from common import process

    return process(*args, fail=False).returncode


def once(c, book, a, key, data, user, base):
    if a in PURE:
        _, m = read_state(c, ci=a == "ci")
        return handle(c, m, book, a, key, data, user, base)
    with mutex():
        if remote(c):
            refresh(c)
        revision, m = read_state(c)
        data = dict(data)
        expected = data.pop("_rev", None)
        ticket = data.pop("_ticket", None)
        event = data.pop("_event", None)
        if expected is not None:
            require(
                type(expected) is int and expected == m["rev"], "期望协调版本已失效"
            )
        if ticket is not None:
            require(ticket not in m.get("operations", {}), "重复操作，先重读结果")
        if event and a == "new":
            require(
                digest(event) not in m.get("requests", {}),
                "需求事件已存在，请恢复原任务",
            )

        before = digest(m)
        import copy

        original = copy.deepcopy(m)
        pending = engine.pending_new(c, m) if a == "recover-new" else None
        if a in ("new", "recover-new"):
            if pending and pending.get("event"):
                require(
                    pending["event"] not in m.get("requests", {}),
                    "同一需求已在另一工作树办结，保留现场",
                )
            require(
                not engine.open_items(m)
                or data.get("parallel") is True
                or (pending and pending.get("id") == key),
                "已有任务，请先查重；确认独立并行使用 parallel=true 和独立工作树",
            )
        try:
            if a in ("new", "recover-new"):
                result = engine.create(
                    c, m, key, data, user, event=event, recover=a == "recover-new"
                )
            else:
                result = handle(c, m, book, a, key, data, user, base)
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as error:
            if checked(book, a) and key:
                w = engine.find(original, key)
                if (
                    engine.holds(w, user)
                    and not w.get("closed")
                    and not w.get("pause")
                    and not w.get("cancelled")
                ):
                    engine.record_failure(c, w, a, str(error))
                    if a == "accept":
                        w["history"].append(
                            dict(at=now(), observation=data.get("items"), invalid=True)
                        )
                        w.pop("acceptance", None)
                        w.pop("review", None)
                        w.pop("quality", None)
                    commit_state(c, revision, original, user, "failure-" + a)
            raise
        if digest(m) != before:
            subject = result["id"] if a in ("new", "recover-new") else key
            if a == "feedback":
                subject = result["issue"].get("work")
            w = next(
                (x for x in m["work"].values() if subject in (x["id"], x["key"])), None
            )
            if w and a in (
                "implement",
                "architecture",
                "red",
                "verify",
                "review",
                "accept",
                "close",
                "design",
                "propose",
                "approve",
                "resolve",
                "triage",
                "rebase-plan",
                "link-correction",
                "new",
                "recover-new",
            ):
                require(engine.holds(w, user), "认领在动作结束前过期，先重新核实工作")
                cp = w.get("checkpoint", {})
                clean = not git("status", "--porcelain")
                head = oid("HEAD")
                w["checkpoint"] = dict(
                    head=head,
                    clean=clean,
                    at=now(),
                    note=cp.get("note", ""),
                    action=a,
                    shared=bool(clean and cp.get("shared") and head == cp.get("head")),
                )
                if checked(book, a) and w.get("last_failure", {}).get("action") == a:
                    w.setdefault("history", []).append(
                        dict(recovered=w.pop("last_failure"), at=now())
                    )
                    w.update(attempts=0, failures={})
            if pending and pending.get("event"):
                m.setdefault("requests", {})[pending["event"]] = dict(
                    title=pending["title"], id=result["id"]
                )
            if event and a == "new":
                m.setdefault("requests", {})[digest(event)] = dict(
                    title=key, id=result["id"]
                )
            receipt = dict(
                action=a,
                expected_revision=original["rev"],
                input=digest(data),
                result=digest(result),
                work=w["id"] if w else None,
                epoch=w.get("epoch") if w else None,
                version=w.get("proposal") if w else None,
                at=now(),
                actor=user,
                effect="blocked" if result.get("blocked") else "recorded",
                references={
                    k: result[k]
                    for k in (
                        "rid",
                        "run",
                        "commit",
                        "version",
                        "target",
                        "candidate",
                        "snapshot",
                    )
                    if isinstance(result.get(k), str)
                },
            )
            if ticket:
                m.setdefault("operations", {})[ticket] = receipt
            m["last_receipt"] = receipt
            commit_state(c, revision, m, user, a)
            if a in ("new", "recover-new"):
                safe(engine.CREATE_INTENT).unlink(missing_ok=True)
            result = dict(result, receipt=receipt)
        return result


def skill_digest(c, book):
    # Hash relative names and contents so native/private installations agree on
    # semantics while the selected root remains fixed in the project config.
    root = safe(Path(c["skills"]) / book["skill"])
    contents = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root)
        if "__pycache__" in name.parts or path.suffix in (".pyc", ".pyo"):
            continue
        if safe(path).is_file():
            contents[name.as_posix()] = path.read_text(encoding="utf-8-sig")
    for name in (
        "flow.py",
        "forge.py",
        "guard.py",
        "flow.sh",
        "flow.ps1",
        "tools/python.sh",
        "tools/python.ps1",
        "tools/unittest_report.py",
        "tools/node_report.mjs",
    ):
        contents[".aidev/" + name] = safe(A / name).read_text(encoding="utf-8-sig")
    return digest(contents)


def verify_baseline(c, book):
    if not c["ready"]:
        return
    b = load(A / "baseline.json")
    review = governance.validate(c, b)
    require(
        b.get("config") == digest(c)
        and b.get("catalog") == digest(book)
        and b.get("skills") == skill_digest(c, book),
        "受信配置、Skill 或动作表已变化，先单独审查并更新基线",
    )
    return review


def run(args, data):
    c = settings()
    book = catalog(c)
    allowed = (
        {r["action"] for r in book["routes"]} | set(book["events"]) | PURE | GLOBAL
    )
    require(args.action in allowed, "未知操作 " + args.action)
    require(not {"_event", "_ticket"} & data.keys(), "保留参数不可由外部指定")
    if args.action not in (PURE - {"ci"}) | {"baseline", "refresh"}:
        verify_baseline(c, book)
    if args.action == "cycle" and data.get("intent") == "decision":
        data = dict(data, intent="resume")
    if args.action == "cycle":
        return dispatcher.execute(
            sys.modules[__name__], c, book, args.key, args.actor, data
        )
    if args.action == "advance":
        results = []
        for _ in range(len(book["autonomous"]) + 1):
            state = once(c, book, "status", args.key, {}, args.actor, None)
            if state["action"] not in book["autonomous"]:
                return dict(completed=results, next=state)
            require(state["action"] not in results, "同一输入没有进展")
            once(c, book, state["action"], state["id"], {}, args.actor, None)
            results.append(state["action"])
        raise ValueError("推进越过限定动作预算")
    return once(c, book, args.action, args.key, data, args.actor, args.base)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(
        description="AI 工程工具。用户通过当前 Agent 发出需求。"
    )
    p.add_argument("action", nargs="?", default="status")
    p.add_argument("key", nargs="?")
    p.add_argument("--input", help="JSON 文件路径、内联对象或 - 标准输入")
    p.add_argument("--actor", default=os.getenv("AIDEV_ACTOR"))
    p.add_argument("--base")
    args = p.parse_args()
    try:
        if args.actor is None and args.action not in ("status", "audit"):
            args.actor = "local"
        require(args.actor is None or filled(args.actor), "执行者不能为空")
        raw = args.input
        data = (
            decode(
                sys.stdin.buffer.read().decode("utf-8-sig")
                if raw == "-"
                else (
                    raw
                    if raw.lstrip().startswith("{")
                    else Path(raw).read_text(encoding="utf-8-sig")
                )
            )
            if raw
            else {}
        )
        require(isinstance(data, dict), "输入必须为结构化 JSON 对象")
        result = run(args, data)
        print(json.dumps(dict(result, ok=True), ensure_ascii=False, allow_nan=False))
    except (
        ValueError,
        KeyError,
        IndexError,
        OSError,
        RuntimeError,
        TypeError,
        subprocess.SubprocessError,
        AttributeError,
    ) as e:
        print(
            json.dumps(
                dict(ok=False, error=str(e)[:1500], action=args.action),
                ensure_ascii=False,
            )
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
