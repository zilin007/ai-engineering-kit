"""Project scheduling and maintenance. All workflow state lives in the caller's CAS ledger.
No network writes other than explicitly authorized publication to coord_remote.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import common
from tools import knowledge as kb
from tools.knowledge import digest, git, need, require

READ = {
    "care-schedule",
    "care-status",
    "care-audit",
    "care-index",
    "care-search",
    "care-graph",
}
WRITE = {
    "care-register",
    "care-fail",
    "care-scan",
    "care-finish",
    "care-publish",
    "care-reconcile",
}
POLICY = Path(".aidev/policy/maintenance.json")


def clock():
    return datetime.now(timezone.utc).replace(microsecond=0)


def stamp():
    return clock().isoformat()


def tz(name):
    if re.fullmatch(r"[+-](0\d|1[0-4]):[0-5]\d", name):
        return datetime.strptime(name, "%z").tzinfo
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        raise ValueError("本机不可用的时区。配置 IANA 时区数据或用固定 ±HH:MM")


def schedule(c):
    policy = common.load(POLICY)
    require(
        policy["cadence"] in ("weekly", "daily")
        and type(policy["weekday"]) is int
        and 1 <= policy["weekday"] <= 7
        and type(policy["quiet_unchanged"]) is bool,
        "调度周期无效",
    )
    require(
        re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", policy["time"]), "调度时间需要 HH:MM"
    )
    require(
        type(policy["batch_size"]) is int and 1 <= policy["batch_size"] <= 1000,
        "维护批次需要 1–1000",
    )
    zone = tz(c["timezone"])
    current = clock().astimezone(zone)
    hour, minute = map(int, policy["time"].split(":"))
    start = current.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
    period = timedelta(days=7 if policy["cadence"] == "weekly" else 1)
    if period.days == 7:
        start -= timedelta(days=(current.isoweekday() - policy["weekday"]) % 7)
    if start.timestamp() > current.timestamp():
        start -= period
    # Absolute trigger identity prevents a repeated hour producing a second run.
    job = "care-" + digest([need(c["project_id"]), c["target"]])[:20]
    prompt = (
        f"打开已绑定工作区，核对任务 {job}，读取 AGENTS.md 和 "
        f"{c.get('skills', '.agents/skills')}/aidev-sop/SKILL.md。"
        "按原登记主端身份用 intent=maintenance 进入 cycle，提交可核实的原生事件。"
        "核实目标、来源清单及上次未办项。只执行获准的维护，不接管业务或代批。"
        "汇报异常、待办变化或已生效变更，健康且无变化时静默。"
    )
    return {
        **policy,
        "job": job,
        "project": c["project_id"],
        "target": c["target"],
        "zone": c["timezone"],
        "window": start.astimezone(timezone.utc).isoformat(),
        "next": (start + period).astimezone(timezone.utc).isoformat(),
        "today": current.date().isoformat(),
        "policy": digest([job, c["timezone"], policy]),
        # Keep calendar/cursor identity independent of host instructions.
        "prompt": prompt,
        "prompt_digest": digest(prompt),
    }


def target(c):
    remote = c.get("coord_remote", "")
    if remote:
        require(re.fullmatch(r"[A-Za-z0-9_][\w.-]*", remote), "无效 coord_remote")
    ref = ("refs/remotes/" + remote + "/" if remote else "refs/heads/") + c["target"]
    git("check-ref-format", ref)
    return git("rev-parse", "--verify", ref + "^{commit}", quiet=True)


def reg_update(st, s, data, actor):
    mode = data["mode"]
    prev = st.get("registration", {})
    require(data.get("job") == s["job"], "任务与项目、主线不匹配")
    require(
        mode in ("scheduled", "foreground", "disabled"),
        "mode 必须为 scheduled、foreground 或 disabled",
    )
    rec = {
        "owner": actor,
        "mode": mode,
        "job": s["job"],
        "policy": s["policy"],
        "proof": need(data.get("proof"), "调度证据"),
    }
    require(common.filled(rec["proof"]), "调度证据不能是占位符")
    if mode == "scheduled":
        require(
            data.get("prompt") == s["prompt"],
            "需回读相同任务的实际提示词并匹配 care-schedule.prompt",
        )
        rec["prompt_digest"] = s["prompt_digest"]
        rec["zone"] = s["zone"]
        for field in ("native_id", "workspace", "next"):
            rec[field] = need(data.get(field), field, 500)
        require(
            data["next"] == s["next"] and data.get("zone") == s["zone"],
            "原生任务时区或下一个触发时刻不匹配",
        )
    if all(prev.get(k) == v for k, v in rec.items()):
        return prev
    if prev:
        require(
            type(data.get("epoch")) is int and data["epoch"] == prev["epoch"],
            "主端登记版本已变，请重新回读",
        )
    if prev.get("mode") == "scheduled" and (
        actor != prev["owner"]
        or mode != "scheduled"
        or prev["native_id"] != rec.get("native_id")
        or prev["workspace"] != rec.get("workspace")
    ):
        rec["handover"] = need(data.get("handover"), "旧任务已停用或受控迁移的核实依据")
    require(not st.get("active"), "维护窗口已被认领，先按原授权完成或记录失败")
    same = prev and all(
        prev.get(k) == rec.get(k)
        for k in (
            "job",
            "native_id",
            "policy",
            "owner",
            "mode",
            "workspace",
            "prompt_digest",
        )
    )
    rec.update(
        at=prev["at"] if same else stamp(),
        epoch=prev.get("epoch", 0) + int(not same),
        readback_at=stamp(),
    )
    if prev and not same:
        st.setdefault("registrations", []).append(prev)
    elif same and "handover" in prev:
        rec["handover"] = prev["handover"]
    st["registration"] = rec
    return rec


def health(st, s):
    r = st.get("registration", {})
    policy_ok = r.get("job") == s["job"] and r.get("policy") == s["policy"]
    prompt_ok = (
        r.get("mode") != "scheduled" or r.get("prompt_digest") == s["prompt_digest"]
    )
    background = st.get("background", {})
    last = (
        background.get("at") if background.get("epoch") == r.get("epoch", 0) else None
    )
    if not r:
        mode = "unregistered"
    elif not policy_ok:
        mode = "policy-changed"
    elif not prompt_ok:
        mode = "prompt-changed"
    elif r["mode"] != "scheduled":
        mode = r["mode"]
    elif st.get("background_error", {}).get("epoch") == r["epoch"]:
        mode = "background-failed"
    elif last and background.get("started", last) >= s["window"]:
        mode = "run-recorded"
    elif r["at"] >= s["window"]:
        mode = "pending-first-run"
    else:
        mode = "overdue"
    return {
        "scheduling": mode,
        "registration": r,
        "last_background": last,
        "last_foreground": st.get("foreground"),
        "last_success": st.get("last_success"),
        "last_effective": st.get("last_effective"),
        "background_error": st.get("background_error"),
        "window": s["window"],
        "next": s["next"],
        "job": s["job"],
        "due": st.get("last_started", st.get("last_success", "")) < s["window"],
        "registered": bool(r) and policy_ok and prompt_ok,
    }


def pending_due(st, s):
    return any(r["until"] <= s["today"] for r in st.get("deferred", {}).values())


def pending_proposals(st):
    return {
        k: v
        for k, v in st.get("proposals", {}).items()
        if v["state"] not in ("effective", "returned", "superseded")
    }


def is_disputed(meta, prop):
    return any(
        issue["source"] == prop["report"]
        and issue["blocking"]
        and issue["state"] in ("open", "assigned")
        for issue in meta.get("issues", {}).values()
    )


def withdrawn(meta, prop):
    for wid in prop.get("work", ()):
        obj = meta.get("work", {}).get(wid, {})
        if (
            not obj.get("integrated")
            or obj.get("correction_required")
            or obj.get("cancelled")
            or any(
                issue.get("work") == wid
                and issue["blocking"]
                and issue["state"] in ("open", "assigned")
                for issue in meta.get("issues", {}).values()
            )
        ):
            return True
    return False


def needs_reconciliation(st, meta, head):
    return any(
        p.get("checked") != head
        or (is_disputed(meta, p) or withdrawn(meta, p)) != (p["state"] == "blocked")
        for p in pending_proposals(st).values()
    )


def permitted(st, meta):
    """Remove entries with withdrawn business evidence or unresolved delivery feedback."""
    published = dict(st.get("published", {}))
    for prop in st.get("proposals", {}).values():
        if prop["state"] != "effective":
            continue
        if is_disputed(meta, prop) or withdrawn(meta, prop):
            for path, oid in prop["files"].items():
                if published.get(path) == oid:
                    published.pop(path)
    return published


def hint(c, meta):
    if not c.get("ready"):
        return {}
    s = schedule(c)
    st = meta.get("care", {})
    h = health(st, s)
    a = st.get("active")

    def step(action, msg, **extra):
        return {
            "action": action,
            "reason": msg,
            "skill": "aidev-sop",
            **extra,
        }

    if a:
        return step(
            "care-publish" if a["phase"] == "prepared" else "care-finish",
            "核对现有认领与前次结果，继续该窗口，过期时先 care-scan 接管",
            owner=a["owner"],
            run=a["id"],
        )
    if not h["registered"]:
        if h["scheduling"] == "prompt-changed":
            return step(
                "care-register",
                "原生任务提示词已过期，按原 job 与 native_id 授权更新并回读，禁止重复创建",
                owner=h["registration"]["owner"],
                native_id=h["registration"]["native_id"],
                epoch=h["registration"]["epoch"],
            )
        return step(
            "care-register",
            "先按 care-schedule 查重及回读，无法注册时登记 foreground 并说明缺口",
        )
    tip = target(c)
    if not tip:
        return {}
    if needs_reconciliation(st, meta, tip):
        return step("care-reconcile", "目标已前移，核对维护提案是否真正落地")
    if (
        h["due"]
        or history_gap(st, tip)
        or tip != st.get("cursor")
        or pending_due(st, s)
        or (st.get("published") and st.get("visibility") != digest(permitted(st, meta)))
        or st.get("next_review", "9999-12-31") <= s["today"]
    ):
        return step("care-scan", "定期巡检或目标、知识来源有变化，执行增量核账")
    return {}


def verify_origin(st, s, data, actor):
    r = st.get("registration", {})
    trigger = data.get("trigger", "foreground")
    require(trigger in ("foreground", "native", "event"), "无效触发类型")
    if trigger == "native":
        require(
            r.get("mode") == "scheduled"
            and r["owner"] == actor
            and r["policy"] == s["policy"]
            and r.get("prompt_digest") == s["prompt_digest"]
            and r["job"] == s["job"]
            and type(data.get("epoch")) is int
            and data.get("epoch") == r["epoch"]
            and data.get("native_id") == r["native_id"],
            "旧调度端、任务标识或调度代次已失效",
        )
        need(data.get("receipt"), "原生运行的真实证据")
        require(common.filled(data["receipt"]), "原生回执不能是占位符")
    if trigger != "foreground":
        need(data.get("event"), "不可复用的宿主事件标识", 300)
        require(common.filled(data["event"]), "事件标识不能是占位符")
    if "epoch" in data and trigger != "native":
        raise ValueError("请核对原生任务 trigger，禁止冒充前台")
    return trigger


def event_key(s, data, origin):
    # The same invocation can be redelivered after the target, policy or
    # registration moves. Reuse its outcome without renewing scheduler health.
    if origin == "foreground":
        return ""
    native = data["native_id"] if origin == "native" else None
    return digest([s["job"], origin, native, data["event"].strip()])


def touched(oid):
    row = git("rev-list", "--parents", "-1", oid).split()
    before = [row[1]] if len(row) > 1 else []
    return [
        s
        for s in git(
            "diff-tree",
            "--no-commit-id",
            "-r",
            "--root",
            "--no-renames",
            "--name-only",
            "-z",
            *before,
            oid,
        ).split("\0")
        if s
    ]


def classify(meta, head, commit, paths):
    # Do not upgrade partial or unmatched deliveries into ordinary verified sources.
    info = {"paths": paths, "kind": "commit"}
    closures = [
        p
        for p in paths
        if re.fullmatch(r"\.aidev/changes/[^/]+/(delivery|closed)\.json", p)
    ]
    if closures:
        info.update(kind="delivery", verified=True, work=[])
        for p in closures:
            matches = []
            for wid, w in meta.get("work", {}).items():
                integ = w.get("integrated") or {}
                verified = integ.get("target")
                if (
                    w.get("key") == p.split("/")[2]
                    and verified
                    and not withdrawn(meta, {"work": [wid]})
                    and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", verified)
                    and git("merge-base", verified, head, quiet=True) == verified
                ):
                    here = git("rev-parse", "--verify", commit + ":" + p, quiet=True)
                    if here and here == git(
                        "rev-parse", "--verify", verified + ":" + p, quiet=True
                    ) == git("rev-parse", "--verify", head + ":" + p, quiet=True):
                        matches.append(wid)
            if len(matches) != 1:
                info["verified"] = False
            else:
                info["work"].extend(matches)
                work = meta["work"][matches[0]]
                info["watch"] = sorted(
                    set(info.get("watch", []))
                    | set(work.get("architecture", {}).get("paths", []))
                )
    return info


def history_gap(st, head):
    if git("rev-parse", "--is-shallow-repository") == "true":
        return {"gap": "浅克隆，补齐权威历史再执行", "target": head}
    base = st.get("batch_target") or st.get("cursor")
    if base and git("merge-base", base, head, quiet=True) != base:
        return {
            "gap": "目标历史已改写，需先恢复或经独立治理重建可审计映射",
            "target": head,
            "base": base,
        }
    return {}


def inventory(c, meta, st, s, head):
    """Freeze a bounded batch. Never advance a frontier while unaccounted entries remain."""
    require(head, "没有可用的权威目标，请核对首个提交及允许同步的引用")
    base = st.get("cursor", "")
    gap = history_gap(st, head)
    if gap:
        return gap
    files = kb.tree(head)
    cards, bad = kb.inspect(head, files, permitted(st, meta), s["today"])
    pending = pending_proposals(st)
    reserved = {
        name
        for proposal in pending.values()
        if proposal["state"] != "review"
        for name in proposal["files"]
    }
    deferred = st.get("deferred", {})
    ledger = st.get("ledger", {})
    work = {}
    known_outputs = st.get("published", {})
    ignored = {}
    due = {}
    for source, task in deferred.items():
        if task["until"] <= s["today"] and not source.startswith("card:"):
            work[source] = classify(meta, head, source, task["source"]["paths"])
    # Order all parent histories. Completed items are remembered when a large range spans multiple batches.
    unseen = (
        oid
        for oid in git(
            "rev-list",
            "--topo-order",
            "--reverse",
            base + ".." + head if base else head,
        ).splitlines()
        if oid not in ledger
    )
    more = False
    for i, oid in enumerate(unseen):
        if i >= s["batch_size"]:
            more = True
            break
        paths = touched(oid)
        kept = []
        for path in paths:
            if re.fullmatch(
                r"\.aidev/(?:reports/(?:maintenance|delivery)/[^/]+/v[1-9]\d*\.md"
                r"|(?:maintenance/runs|reviews/distilled)/[^/]+\.(?:json|md))",
                path,
            ) and git("ls-tree", oid, "--", ":(literal)" + path).startswith(
                "100644 blob "
            ):
                continue
            if (
                path in known_outputs
                and git("rev-parse", "--verify", oid + ":" + path, quiet=True)
                == known_outputs[path]
                and git("ls-tree", oid, "--", ":(literal)" + path).startswith(
                    "100644 blob "
                )
            ):
                continue
            kept.append(path)
        if not kept:
            ignored[oid] = "仅运行回执、无内容变化或已核实的维护产物"
        else:
            work[oid] = classify(meta, head, oid, kept)
    for cid, card in cards.items():
        if (
            card["meta"]["state"] != "current"
            or card["path"] in reserved
            or not card["reasons"]
        ):
            continue
        key = "card:" + cid
        if deferred.get(key, {}).get("until", "") > s["today"]:
            continue
        due[key] = {
            "kind": "review",
            "paths": [card["path"]],
            "reasons": card["reasons"],
        }
    for key, task in deferred.items():
        if key.startswith("card:") and task["until"] <= s["today"] and key not in due:
            # A dependency may have recovered or the card may have disappeared.
            # Require closure of the old obligation to avoid a permanent due loop.
            due[key] = {
                "kind": "recheck",
                "paths": task["source"]["paths"],
                "reasons": ["原延期已到期，核实卡片和关联状态的变化"],
            }
    return {
        "target": head,
        "base": base,
        "sources": {**work, **due},
        "excluded": ignored,
        "more": more,
        "due_cards": due,
        "invalid": bad,
        "pending": list(pending),
        "monthly": s["today"][:7] != st.get("month"),
        "upcoming": {
            card["path"]: card["meta"]["review_on"]
            for card in cards.values()
            if card["meta"]["state"] == "current"
            and card["path"] not in reserved
            and not card["reasons"]
        },
    }


def draft(a):
    base = {"run": a["id"], "epoch": a["epoch"]}
    details = {"owner": a["owner"], "expires": a["expires"], "origin": a["origin"]}
    if a["phase"] == "prepared":
        return {
            **base,
            "action": "care-publish",
            **details,
            "template": base,
            "branch": a["proposal"]["branch"],
        }
    decisions = {src: {"action": "", "reason": ""} for src in a["manifest"]["sources"]}
    return {
        **base,
        "action": "care-finish",
        **details,
        **a["manifest"],
        "decisions": decisions,
        "card_schema": kb.CARD,
        "template": {**base, "audit": "", "result": "", "decisions": decisions},
    }


def scan(c, meta, st, s, data, actor, readonly=False):
    head = target(c)
    if readonly:
        if "base" in data:
            head = data["base"]
            require(
                re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head)
                and git("rev-parse", "--verify", head + "^{commit}") == head,
                "审计目标需提供完整提交标识",
            )
        view = inventory(c, meta, st, s, head)
        return {
            **view,
            "errors": ([view["gap"]] if view.get("gap") else [])
            + list(view.get("invalid", {}).values()),
            "scheduling": health(st, s),
            "active": st.get("active", {}).get("id"),
            "pending_proposals": pending_proposals(st),
            "deferred": st.get("deferred", {}),
        }
    origin = verify_origin(st, s, data, actor)
    registration = st.get("registration", {})
    trigger = event_key(s, data, origin)
    legacy = digest(
        [s["job"], registration.get("epoch"), origin, data.get("event"), head]
    )
    events = st.get("events", {})
    if trigger and (trigger in events or legacy in events):
        return {
            "status": "duplicate",
            "run": events.get(trigger) or events[legacy],
            "pending": list(pending_proposals(st)),
        }
    active = st.get("active")
    if active:
        if active["expires"] > stamp():
            require(actor == active["owner"], "窗口已由另一个执行者认领")
            require(
                active["origin"] == origin and active["event"] in (trigger, legacy),
                "请先核实并续办原事件，不能混用触发来源",
            )
        else:
            require(
                data.get("takeover") == active["id"],
                "认领已过期，核实后以 takeover 指定 run 接管",
            )
            active.update(
                owner=actor,
                epoch=active["epoch"] + 1,
                expires=(
                    clock() + timedelta(minutes=c.get("lease_minutes", 120))
                ).isoformat(),
            )
            if active["event"] and active["event"] != trigger:
                st.setdefault("events", {})[active["event"]] = active["id"]
            active.update(
                origin=origin,
                event=trigger,
                receipt=data.get("receipt") if origin == "native" else None,
            )
        return draft(active)
    require(head, "无目标提交")
    gap = history_gap(st, head)
    if gap:
        return {"status": "incomplete", **gap}
    if needs_reconciliation(st, meta, head):
        return {
            "status": "check-proposals",
            "action": "care-reconcile",
            "pending": list(pending_proposals(st)),
        }
    health_info = health(st, s)
    if (
        head == st.get("cursor")
        and not health_info["due"]
        and not pending_due(st, s)
        and (
            not st.get("published")
            or st.get("visibility") == digest(permitted(st, meta))
        )
        and st.get("next_review", "9999-12-31") > s["today"]
        and (
            not trigger
            or (origin == "native" and health_info["scheduling"] == "run-recorded")
        )
    ):
        if trigger and st.get("background", {}).get("run"):
            # A different provider event can name a window already handled.
            # Remember the alias so it cannot refresh a later window either.
            st.setdefault("events", {})[trigger] = st["background"]["run"]
        return {
            "status": "pending"
            if pending_proposals(st) or st.get("deferred") or st.get("invalid")
            else "already-covered",
            "pending": list(pending_proposals(st)),
            "deferred": st.get("deferred", {}),
            "target": head,
        }
    info = inventory(c, meta, st, s, head)
    if info.get("gap"):
        return {"status": "incomplete", **info}
    serial = len(st.get("runs", [])) + 1
    active = st["active"] = {
        "id": digest(
            [s["job"], serial, s["policy"], s["window"], head, sorted(info["sources"])]
        )[:24],
        "owner": actor,
        "epoch": 1,
        "expires": (
            clock() + timedelta(minutes=c.get("lease_minutes", 120))
        ).isoformat(),
        "phase": "claimed",
        "manifest": info,
        "policy": s["policy"],
        "window": s["window"],
        "origin": origin,
        "event": trigger,
        "at": stamp(),
        "registration": registration.get("epoch"),
        "receipt": data.get("receipt") if origin == "native" else None,
    }
    return draft(active)


def claim(st, s, actor, data):
    a = st.get("active")
    require(
        a
        and a["id"] == data.get("run")
        and a["owner"] == actor
        and type(data.get("epoch")) is int
        and a["epoch"] == data.get("epoch"),
        "无有效认领，需核实 run、执行者及代次",
    )
    require(a["expires"] > stamp(), "窗口认领已到期")
    return a


def add_report(meta, st, signature, body, title, path, **details):
    key = "care-" + digest(signature)[:24]
    if key not in meta.setdefault("reports", {}):
        meta["reports"][key] = {
            "kind": "maintenance",
            "at": stamp(),
            "path": path or "aidev-meta:state.json#reports/" + key,
            "summary": title,
            "version": 1,
            "work": None,
            "body": body,
            **details,
        }
    return key


def failure(c, st, s, actor, data, meta):
    reason = need(data.get("reason"), "失败原因")
    if data.get("run"):
        a = claim(st, s, actor, data)
        if a["phase"] == "prepared":
            require(
                data.get("publish_not_started") is True,
                "提案发布结果未知，先核实分支再决定恢复或撤销",
            )
            prop = a["proposal"]
            require(
                not git(
                    "rev-parse", "--verify", "refs/heads/" + prop["branch"], quiet=True
                ),
                "已生成本地提案，须续办发布",
            )
            remote = c.get("coord_remote")
            if remote:
                common.validate_remote(common.remote(c))
                require(
                    not git("ls-remote", remote, "refs/heads/" + prop["branch"]),
                    "已生成远端提案，须续办发布",
                )
        origin = a["origin"]
        run = a["id"]
        trigger = a["event"]
        receipt = a["receipt"]
        st.pop("active")
    else:
        origin = verify_origin(st, s, data, actor)
        require(origin == "native", "无窗口仅可登记真实原生任务失败")
        trigger = event_key(s, data, origin)
        if trigger in st.get("events", {}):
            return {"status": "duplicate", "run": st["events"][trigger]}
        require(
            st.get("active", {}).get("event") != trigger,
            "本事件已认领，请按原 run、epoch 记录失败",
        )
        receipt = data["receipt"]
        run = trigger[:24]
    if trigger:
        st.setdefault("events", {})[trigger] = run
    entry = {
        "at": stamp(),
        "reason": reason,
        "origin": origin,
        "event": trigger,
        "receipt": receipt,
        "actor": actor,
        "run": run,
        "status": "failed",
    }
    if origin == "native":
        st["background_error"] = {**entry, "epoch": st["registration"]["epoch"]}
    entry["report"] = add_report(
        meta,
        st,
        [s["job"], "failure", reason],
        reason,
        "维护受阻：" + reason[:120],
        None,
    )
    st.setdefault("runs", []).append(entry)
    return entry


def plan_cards(a, st, files, today):
    head = a["manifest"]["target"]
    cards, bad = kb.inspect(head, files, st.get("published", {}), today)
    changes = {}
    decisions = a["decisions"]
    groups = {}
    for key, source in a["manifest"]["sources"].items():
        d = decisions[key]
        need(d.get("reason"), "来源处置理由")
        require(common.filled(d["reason"]), "来源处置理由不能是占位符")
        act = d.get("action")
        if act == "defer":
            require(
                kb.review_date(d["until"]) > date.fromisoformat(today),
                "延期须给出未来复查日",
            )
            continue
        if source["kind"] == "review":
            require(
                (act in ("retire", "update") and d["card"]["id"] == key[5:])
                or (act == "create" and d["card"].get("replaces") == key[5:]),
                "到期或失效卡片必须更新、停用或延期",
            )
        elif source["kind"] == "recheck":
            require(act == "none", "旧延期已无原复核对象，请核实原因后关闭或再次延期")
        if act == "none":
            require(
                source.get("verified", True),
                "未核实的工程交付要延期并复查，不能免除",
            )
            continue
        require(
            act in ("create", "update", "retire"),
            "处置 action 需要 none/defer/create/update/retire",
        )
        require(source.get("verified", True), "交付来源尚未核实集成，不能直接沉淀")
        card = d["card"]
        cid = card["id"]
        path = kb.card_path(cid)
        if cid not in groups:
            groups[cid] = {"op": d, "items": [], "paths": set()}
        group = groups[cid]
        require(
            act == group["op"]["action"] and card == group["op"]["card"],
            "同一主题需合并一致的卡片内容",
        )
        group["items"].append(key)
        for name in source["paths"] + source.get("watch", []):
            if not name.startswith(kb.CARDS):
                group["paths"].add(name)
    for cid, group in groups.items():
        rendered = kb.serialize(
            group["op"], cid, cards, head, files, group["items"], group["paths"], today
        )
        require(not set(changes) & set(rendered), "不能同时替代和修改同一卡片")
        changes.update(rendered)
    current = set(cards)
    for cid, text in changes.items():
        path = kb.card_path(cid)
        require(
            path not in bad
            and not any(
                path in p["files"] and p["state"] != "review"
                for p in pending_proposals(st).values()
            ),
            "待办提案占用该卡片或旧卡无效",
        )
        current.add(cid)
    require(len({k.casefold() for k in current}) == len(current), "卡片 ID 大小写冲突")
    for cid, text in changes.items():
        m, _ = kb.parse_card(text, kb.card_path(cid))
        for ref in m["links"]:
            if not kb.file_link(m, ref):
                require(ref in current, "关联卡片不存在 " + ref)
    return {kb.card_path(cid): body for cid, body in changes.items()}


def validate_manifest(c, meta, st, s, a):
    """Feedback, expiry and history can change independently of the target ref."""
    require(a["policy"] == s["policy"], "策略变化，请保存失败原因再重开")
    info = a["manifest"]
    head = info["target"]
    require(head == target(c), "目标已变，请记录 care-fail 后从原游标重开")
    require(
        not needs_reconciliation(st, meta, head)
        and inventory(c, meta, st, s, head) == info,
        "范围、来源、反馈或复查期限变化，先记录失败并重新扫描",
    )


def finish(c, meta, st, s, data, actor):
    a = claim(st, s, actor, data)
    if a["phase"] == "prepared":
        return draft(a)
    validate_manifest(c, meta, st, s, a)
    info = a["manifest"]
    head = info["target"]
    require(not data.get("gap"), "存在未补齐范围，请记录 care-fail")
    for k in ("audit", "result"):
        a[k] = need(data.get(k), k)
        require(common.filled(a[k]), k + " 不能是占位符")
    decisions = data.get("decisions")
    require(
        type(decisions) is dict and set(decisions) == set(info["sources"]),
        "必须逐一覆盖窗口内每笔来源，不能额外填入",
    )
    a["decisions"] = decisions
    files = kb.tree(head)
    changes = plan_cards(a, st, files, s["today"])
    if not changes:
        claim(st, s, actor, data)
        return complete(c, meta, st, s, a, {}, None)
    key = a["id"]
    branch = "aidev-care/" + key
    path = f".aidev/reports/maintenance/{key}/v1.md"
    require(path not in files, "报告已存在，先核实提案")
    changes[path] = body(a, "以下资料为提案，实际生效状态需要核对权威目标与协调记录。")
    a["proposal"] = {
        "branch": branch,
        "target": head,
        "report": path,
        "content": changes,
    }
    a["phase"] = "prepared"
    return draft(a)


def body(a, status):
    info = a["manifest"]
    text = [
        f"# 巡检 · {a['id']}",
        f"目标范围 `{info['base'] or 'root'}..{info['target']}`。触发来源 {a['origin']}。",
        status,
        "## 巡检与缺口",
        a["audit"],
        "## 结果",
        a["result"],
        "## 来源处置",
    ]
    for key, d in a["decisions"].items():
        text.append(
            f"- `{key}` {d['action']} {d.get('card', {}).get('id', '')} {d.get('until', '')} · {d['reason']}"
        )
    text.append(
        f"排除 {len(info['excluded'])} 项纯运行或已核实派生资料，待续批次 {info['more']}。"
    )
    return "\n\n".join(text) + "\n"


def commit_proposal(prop, start):
    """Build only a frozen additive/update set via a temporary Git index with no checkout."""
    files = {}
    with tempfile.TemporaryDirectory(prefix="aidev-care-") as tmp:
        env = {
            **os.environ,
            "GIT_INDEX_FILE": str(Path(tmp) / "index"),
            "GIT_AUTHOR_NAME": "AI Engineering Maintenance",
            "GIT_COMMITTER_NAME": "AI Engineering Maintenance",
            "GIT_AUTHOR_EMAIL": "maintenance@localhost.invalid",
            "GIT_COMMITTER_EMAIL": "maintenance@localhost.invalid",
            "GIT_AUTHOR_DATE": start,
            "GIT_COMMITTER_DATE": start,
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }

        def run(*args, raw=None):
            r = subprocess.run(
                ["git", *args],
                input=raw,
                check=False,
                capture_output=True,
                env=env,
                timeout=120,
            )
            require(not r.returncode, "构建维护提案失败 " + args[0])
            return r.stdout.decode().strip()

        run("read-tree", prop["target"])
        entries = b""
        for name, text in sorted(prop["content"].items()):
            require(
                re.fullmatch(
                    r"\.aidev/(knowledge/cards/[\w-]+|reports/maintenance/[a-f0-9]{24}/v1)\.md",
                    name,
                ),
                "提案差异越界",
            )
            oid = run("hash-object", "-w", "--stdin", raw=text.encode())
            files[name] = oid
            entries += ("100644 " + oid + "\t" + name + "\0").encode()
        run("update-index", "-z", "--index-info", raw=entries)
        tree = run("write-tree")
        commit = run(
            "commit-tree",
            tree,
            "-p",
            prop["target"],
            "-m",
            "maintenance " + prop["branch"],
        )
        require(set(touched(commit)) <= files.keys(), "维护提交包含其他差异")
    return commit, files


def publish(c, meta, st, s, data, actor):
    a = claim(st, s, actor, data)
    require(a["phase"] == "prepared", "先完成来源处置")
    prop = a["proposal"]
    commit, files = commit_proposal(prop, a["at"])
    ref = "refs/heads/" + prop["branch"]
    local = common.ledger_ref(ref)
    require(
        not local or local == commit, "提案分支出现其他修改，先核实，禁止重复创建或覆盖"
    )
    remote = common.remote(c)
    before = []
    if remote:
        common.validate_remote(remote)
        before = git("ls-remote", "--refs", remote, ref).split()
        require(not before or before == [commit, ref], "存在同名的其他维护提案")
        require(
            not local or before, "已见本地提案但远端分支消失，核对原发布结果，禁止重建"
        )
    if not local:
        _, live = common.read_state(c)
        require(
            live.get("rev") == meta.get("rev")
            and live.get("care", {}).get("active") == a,
            "协调版本或认领已变化，禁止旧端发布",
        )
    # A matching branch is a completed external write. Reconcile that exact
    # commit even when the target moved while the ledger write was interrupted.
    if not (before if remote else local):
        validate_manifest(c, meta, st, s, a)
        generated = plan_cards(a, st, kb.tree(prop["target"]), s["today"])
        require(
            {**generated, prop["report"]: prop["content"][prop["report"]]}
            == prop["content"],
            "提案来源变化，请重新核对",
        )
        if remote:
            base_ref = "refs/heads/" + c["target"]
            require(
                git("ls-remote", "--refs", remote, base_ref).split()
                == [prop["target"], base_ref],
                "远端目标已变化，先核实提案和旧目标",
            )
            require(
                git("ls-remote", "--refs", remote, common.REF).split()
                == [common.ledger_ref(common.REF), common.REF],
                "协调版本已变化，禁止写入",
            )
            claim(st, s, actor, data)
            git(
                "push",
                "--porcelain",
                "--no-follow-tags",
                "--recurse-submodules=no",
                "--force-with-lease=" + ref + ":",
                remote,
                commit + ":" + ref,
                quiet=True,
            )
    if remote:
        require(
            git("ls-remote", "--refs", remote, ref).split() == [commit, ref],
            "发布结果未知，回读相同提案，不得重建",
        )
    if not local:
        claim(st, s, actor, data)
        git("update-ref", "--no-deref", ref, commit, "0" * len(commit))
    return complete(c, meta, st, s, a, files, commit)


def complete(c, meta, st, s, a, files, commit):
    info = a["manifest"]
    rt = a["id"]
    prop = a.get("proposal")
    at = stamp()
    deferred = st.setdefault("deferred", {})
    ledger = st.setdefault("ledger", {})
    new_alert = []
    for oid, note in info["excluded"].items():
        ledger[oid] = {"action": "excluded", "reason": note, "run": rt}
    for key, d in a["decisions"].items():
        action = d["action"]
        record = {"action": action, "reason": d["reason"], "run": rt}
        old = deferred.pop(key, None)
        if action == "defer":
            until = d["until"]
            record["until"] = until
            deferred[key] = {**record, "source": info["sources"][key]}
            if not old or old["reason"] != d["reason"] or old["until"] <= s["today"]:
                new_alert.append((key, d["reason"], until))
        elif action != "none":
            record.update(proposal=rt, card=d["card"]["id"])
        if not key.startswith("card:"):
            ledger[key] = record
    report = None
    if prop:
        report = add_report(
            meta,
            st,
            [rt, "proposal"],
            prop["content"][prop["report"]],
            a["result"],
            prop["report"],
            branch=prop["branch"],
        )
        st.setdefault("proposals", {})[rt] = {
            "branch": prop["branch"],
            "base": info["target"],
            "commit": commit,
            "files": files,
            "report": report,
            "state": "proposed",
            "checked": info["target"],
            "work": sorted(
                {
                    wid
                    for key, d in a["decisions"].items()
                    if d["action"] in ("create", "update", "retire")
                    for wid in info["sources"][key].get("work", [])
                }
            ),
            "sources": [
                k
                for k, d in a["decisions"].items()
                if d["action"] in ("create", "update", "retire")
            ],
        }
    elif new_alert or info["invalid"] or info["sources"] or not s["quiet_unchanged"]:
        signature = (
            [s["job"], new_alert, info["invalid"]]
            if new_alert
            else [s["job"], a["result"], sorted(info["sources"]), info["invalid"]]
        )
        report = add_report(
            meta,
            st,
            signature,
            body(a, "已记录处置，请另核对未办项和生效状态。"),
            a["result"],
            None,
        )
    if info["more"]:
        st["batch_target"] = info["target"]
    else:
        st.pop("batch_target", None)
        st["cursor"] = info["target"]
        st["month"] = s["today"][:7]
        st["last_success"] = at
        st["last_started"] = a["at"]
        # Earlier batches are in the ledger. Keep the trigger reusable until
        # the complete range has been covered by this event.
        if a["event"]:
            st.setdefault("events", {})[a["event"]] = rt
        if a["origin"] == "native":
            st["background"] = {
                "at": at,
                "run": rt,
                "started": a["at"],
                "receipt": a["receipt"],
                "epoch": a["registration"],
            }
            st.pop("background_error", None)
        else:
            st["foreground"] = at
    st["next_review"] = min(info["upcoming"].values(), default="9999-12-31")
    pending = pending_proposals(st)
    status = (
        "pending"
        if pending or deferred or info["invalid"] or info["more"]
        else "covered"
    )
    if status == "covered":
        st["last_effective"] = info["target"]
    entry = {
        "id": rt,
        "at": at,
        "window": a.get("window", s["window"]),
        "actor": a["owner"],
        "origin": a["origin"],
        "event": a["event"],
        "receipt": a["receipt"],
        "registration": a["registration"],
        "status": status,
        "target": info["target"],
        "base": info["base"],
        "report": report,
        "monthly": info["monthly"],
        "audit": a["audit"],
        "result": a["result"],
        "excluded": info["excluded"],
        "decisions": a["decisions"],
    }
    st.setdefault("runs", []).append(entry)
    st["invalid"] = info["invalid"]
    st["visibility"] = digest(permitted(st, meta))
    st.pop("active")
    return {
        "run": rt,
        "status": status,
        "report": report,
        "pending": list(pending),
        "more": info["more"],
        "deferred": deferred,
        "branch": prop["branch"] if prop else None,
        "commit": commit,
        "effective": status == "covered",
    }


def reconcile(c, meta, st, s, data, actor):
    head = target(c)
    require(head, "没有权威目标")
    files = kb.tree(head)
    updates = []
    returned = data.get("return")
    if returned:
        require(not st.get("active"), "等待本轮结束，避免丢失新退回")
        require(
            returned in pending_proposals(st) and data.get("confirmed_absent") is True,
            "退回需核对目标和平台未合入、旧提案已关闭",
        )
        need(data.get("proof"), "核实依据")
        need(data.get("reason"), "退回原因")
    for rid, p in pending_proposals(st).items():
        if rid == returned:
            require(
                not any(
                    files.get(path) == ("100644", oid)
                    for path, oid in p["files"].items()
                ),
                "目标已包含部分或全部提案，先纠正冲突",
            )
            p.update(
                state="returned",
                returned_by=actor,
                reason=data["reason"],
                evidence=data["proof"],
            )
            for source in p["sources"]:
                if source.startswith("card:"):
                    st["next_review"] = s["today"]
                else:
                    st.setdefault("deferred", {})[source] = {
                        "reason": data["reason"],
                        "until": s["today"],
                        "source": {"paths": touched(source)},
                    }
            continue
        p["checked"] = head
        if is_disputed(meta, p) or withdrawn(meta, p):
            p["state"] = "blocked"
            continue
        if (
            history_gap(st, head)
            or git("merge-base", p["base"], head, quiet=True) != p["base"]
        ):
            p["state"] = "history-gap"
            continue
        if p.get("review"):
            # Already present on the target but ineligible. Only a confirmed
            # correction may discharge this obligation, never the old proposal.
            p["state"] = "review"
            continue
        matching = [
            path
            for path, oid in p["files"].items()
            if files.get(path) == ("100644", oid)
        ]
        if len(matching) < len(p["files"]):
            p["state"] = "partial" if matching else "proposed"
            continue
        candidates = {**permitted(st, meta), **p["files"]}
        cards, bad = kb.inspect(head, files, candidates, s["today"])
        problems = {
            card["path"]: card["reasons"]
            for card in cards.values()
            if card["path"] in p["files"]
            and card["meta"]["state"] == "current"
            and card["reasons"]
        }
        problems.update(
            {path: [msg] for path, msg in bad.items() if path in p["files"]}
        )
        if problems:
            # All prospective current cards are withheld together. Retired
            # predecessors are immutable and need no second retirement.
            for card in cards.values():
                if card["path"] in p["files"] and card["meta"]["state"] == "current":
                    problems.setdefault(card["path"], ["pending-review"])
            p.update(state="review", review=problems, at_target=head)
            st["next_review"] = s["today"]
            continue
        for path in matching:
            if path.startswith(kb.CARDS):
                st.setdefault("published", {})[path] = p["files"][path]
        p.update(state="effective", at_target=head)
        updates.append(rid)
        add_report(
            meta,
            st,
            [rid, "effective"],
            f"目标 {head} 逐项匹配提案 {p['commit']} 中的文件内容。检索前还须核对来源和复查日。",
            "已核实维护提案合入 " + rid,
            None,
        )
    if updates:
        visible = permitted(st, meta)
        for p in pending_proposals(st).values():
            if p["state"] == "review" and all(
                files.get(path) == ("100644", visible.get(path))
                and p["files"][path] != visible.get(path)
                for path in p["review"]
            ):
                p.update(state="superseded", corrected_at=head)
    require(target(c) == head, "核实期间目标前移，重新检查")
    return {"target": head, "landed": updates, "pending": pending_proposals(st)}


def dispatch(c, meta, action, key, data, actor):
    s = schedule(c)
    if action in WRITE:
        require(c.get("ready"), "项目基线尚未就绪，不允许维护写入")
    st = meta.get("care", {}) if action in READ else meta.setdefault("care", {})
    if action == "care-schedule":
        return s
    if action == "care-status":
        tip = target(c)
        return {
            **health(st, s),
            "target": tip,
            "gap": history_gap(st, tip).get("gap") if tip else "无目标提交",
            "registrations": st.get("registrations", []),
            "cursor": st.get("cursor"),
            "pending": pending_proposals(st),
            "deferred": st.get("deferred", {}),
            "active": draft(st["active"]) if st.get("active") else None,
            "invalid": st.get("invalid", {}),
            "hint": hint(c, meta),
        }
    if action == "care-register":
        return reg_update(st, s, data, actor)
    if action == "care-fail":
        return failure(c, st, s, actor, data, meta)
    if action == "care-scan":
        return scan(c, meta, st, s, data, actor)
    if action == "care-finish":
        return finish(c, meta, st, s, data, actor)
    if action == "care-publish":
        return publish(c, meta, st, s, data, actor)
    if action == "care-reconcile":
        return reconcile(c, meta, st, s, data, actor)
    if action == "care-audit":
        return scan(c, meta, st, s, data, actor, True)
    require(action in READ, "未知维护动作")
    head = target(c)
    require(head, "没有可读的权威目标")
    idx = kb.index(
        head,
        kb.tree(head),
        permitted(st, meta),
        s["today"],
        data.get("history") is True,
    )
    out = {
        "target": head,
        "warnings": idx["warnings"],
        "history": idx["historical"],
        "nodes": len(idx["nodes"]),
    }
    if action == "care-search":
        out["hits"] = kb.search(idx, key or data["query"], data.get("limit", 12))
    elif action == "care-graph":
        out["graph"] = kb.graph(idx, key or data["focus"], data.get("depth", 2))
    else:
        out["entries"] = {k: v["state"] for k, v in idx["nodes"].items()}
    return out
