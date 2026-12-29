"""Per-issue review, read receipts and a delivery outbox. Everything here lives on aidev-meta."""

from datetime import datetime, timezone, timedelta
from common import LOCAL, now, require, digest, filled, safe


def pending(m, w, blocking=True):
    return [
        i
        for i in m["issues"].values()
        if i.get("work") == w["id"]
        and i["state"] in ("open", "assigned")
        and (not blocking or i["blocking"])
    ]


def issue(m, w, body, author, source, blocking=True, observation=None):
    require(filled(body) and isinstance(blocking, bool), "请提供真实问题及布尔阻断标志")
    ident = w["id"] if w else None
    key = digest([ident, source, observation or author, body, blocking])[:24]
    if key in m["issues"]:
        return m["issues"][key]
    item = dict(
        id=key,
        source=source,
        work=ident,
        text=body,
        by=author,
        at=now(),
        blocking=blocking,
        state="open",
        observation=observation,
    )
    m["issues"][key] = item
    if w and blocking:
        item["against"] = w.get("candidate")
        if not (w.get("integrated") or w.get("prior_integration")):
            w.pop("review", None)
            w.pop("acceptance", None)
        if w.get("integrated") or w.get("prior_integration"):
            item["after_integration"] = True
            w["correction_required"] = True
        elif w.get("closed"):
            w.setdefault("superseded", []).append(w.pop("closed"))
    return item


def initial(m, kind, w, body, summary, **extra):
    wid = w["id"] if w else None
    group = [
        r for r in m["reports"].values() if r["kind"] == kind and r.get("work") == wid
    ]
    version = max([r["version"] for r in group] + [0]) + 1
    rid = f"{kind}/{wid}/v{version}"
    report = dict(
        work=wid,
        version=version,
        summary=summary,
        kind=kind,
        at=now(),
        content=digest(body),
        **extra,
    )
    m["reports"][rid] = report
    return rid, report


def log_review(days=30):
    """Return filenames only. Expiry triggers a review, never an unverified deletion."""
    require(0 < days <= 36500, "原始日志复查天数无效")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).timestamp()
    folder = safe(LOCAL / "logs")
    due = []
    if folder.exists():
        for p in sorted(folder.glob("run-*.log")):
            if safe(p).is_file() and p.stat().st_mtime <= cutoff:
                due.append(p.name)
    return dict(days=days, due=due, auto_delete=False)


def overview(m, days=180):
    require(0 < days <= 36500, "归档天数无效")
    result = []
    for rid, r in m["reports"].items():
        valid = m.get("receipts", {}).get(rid, [])
        seen = next((x["at"] for x in valid if x["kind"] == "read"), None)
        issues = [
            i["id"]
            for i in m["issues"].values()
            if (i["source"] == rid or (r.get("work") and i.get("work") == r["work"]))
            and i["state"] in ("open", "assigned")
        ]
        effects = [e["state"] for e in m["effects"].values() if e["rid"] == rid]
        archived = bool(
            seen
            and not issues
            and not any(x in ("unknown", "planned") for x in effects)
            and not r.get("hold")
            and datetime.fromisoformat(seen) + timedelta(days=days)
            <= datetime.now(timezone.utc)
        )
        result.append(
            dict(
                rid=rid,
                path=r.get("path"),
                summary=r["summary"],
                at=r["at"],
                read=seen,
                issues=issues,
                delivery=effects,
                archived=archived,
                hold=r.get("hold", False),
            )
        )
    return result


def action(m, a, data, actor):
    rid = data.get("rid")
    require(rid in m["reports"], "需要对应报告版本的 rid")
    r = m["reports"][rid]
    w = m["work"].get(r.get("work"))
    if a == "report-hold":
        hold = data.get("hold")
        require(
            type(hold) is bool
            and filled(data.get("source"))
            and filled(data.get("reason")),
            "保留例外或解除须有授权来源和理由",
        )
        change = dict(hold=hold, by=actor, source=data["source"], reason=data["reason"])
        if bool(r.get("hold")) != hold:
            r.setdefault("retention", []).append(dict(change, at=now()))
            r["hold"] = hold
        return dict(rid=rid, hold=hold, history=r.get("retention", []))
    if a == "feedback":
        require(filled(data.get("source")), "需要原始反馈出处")
        criteria = data.get("criteria", [])
        require(
            isinstance(criteria, list) and all(filled(x) for x in criteria),
            "criteria 需要判据 ID 列表",
        )
        if criteria:
            known = r.get("criteria") or [
                x["id"] for x in (w or {}).get("frozen", {}).get("criteria", [])
            ]
            require(set(criteria) <= set(known), "反馈关联的判据不在对应报告内")
        item = issue(
            m,
            w,
            data.get("text"),
            actor,
            rid,
            data.get("blocking", True),
            data["source"],
        )
        if "criteria" in item:
            require(set(item["criteria"]) == set(criteria), "同一反馈不可静默替换判据")
        item.update(
            criteria=criteria, severity="blocking" if item["blocking"] else "comment"
        )
        return dict(issue=item)
    if a == "receipt":
        require(
            filled(data.get("proof")) and filled(data.get("reader")),
            "需提供确切阅者及真实回执",
        )
        logs = m.setdefault("receipts", {}).setdefault(rid, [])
        if not any(
            x["reader"] == data["reader"] and x["proof"] == data["proof"] for x in logs
        ):
            logs.append(
                dict(
                    kind="read",
                    at=now(),
                    reader=data["reader"],
                    proof=data["proof"],
                    recorded_by=actor,
                )
            )
        return dict(read=True, does_not_approve=True, rid=rid)
    channel = data.get("channel")
    require(filled(channel), "需要获授权的送达渠道及目标")
    key = digest([m["project_id"], rid, r["version"], channel])
    effects = m["effects"]
    if a == "send-intent":
        if key in effects:
            return dict(
                send=False, operation=effects[key], reason="先核对原操作，不重复发送"
            )
        e = dict(
            key=key, state="planned", actor=actor, at=now(), rid=rid, channel=channel
        )
        effects[key] = e
        return dict(
            send=True,
            operation=e,
            notice="完成写入后由当前宿主按同一去重键发送，掉线时先对账",
        )
    result = data.get("state")
    require(
        key in effects
        and result in ("shown", "confirmed", "unknown", "not-sent")
        and data.get("key") == key,
        "发送意图或结果无效",
    )
    require(filled(data.get("proof")), "需提供核对依据")
    e = effects[key]
    if e["state"] in ("confirmed", "shown"):
        require(
            result == e["state"] or (result == "confirmed" and e["state"] == "shown"),
            "不能因重试清除已送达结论",
        )
        if result == e["state"]:
            return dict(operation=e)
    if result == "not-sent" and any(
        x["result"] == result and x["proof"] == data["proof"]
        for x in e.get("checks", [])
    ):
        return dict(send=False, operation=e, notice="同一核对结果已使用，重新回读渠道")
    e.setdefault("checks", []).append(
        dict(at=now(), actor=actor, result=result, proof=data["proof"])
    )
    if result == "not-sent":
        require(data.get("verified_absent") is True, "须经渠道确认没有发出")
        e["state"] = "planned"
        return dict(send=True, operation=e, notice="确认未发送，按原去重键补送一次")
    e.update(state=result)
    return dict(operation=e, send=False)


def body(w, p, summary, risks, lessons):
    def esc(s):
        return (
            str(s)
            .replace("\n", " ")
            .replace("|", "\\|")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    lines = [
        f"# {p['key']} · 工程交付",
        summary,
        "## 判据与实际结果",
        "|判据|实际观察|依据|判断|",
        "|---|---|---|---|",
    ]
    for item in w["acceptance"]["items"]:
        crit = next(x for x in p["criteria"] if x["id"] == item["id"])
        lines.append(
            "| "
            + " | ".join(
                esc(x) for x in (crit["text"], item["actual"], item["evidence"], "通过")
            )
            + " |"
        )
    lines += [
        "",
        "## 改动和复核",
        "、".join(w["architecture"]["paths"]),
        w["architecture"]["record"]["boundaries"],
        w["architecture"]["record"]["consumers"],
        "复核方式 " + w["review"]["mode"] + "。" + w["review"]["findings"],
    ]
    for name, v in w["quality"]["result"].get("checks", {}).items():
        r = v.get("report") or {}
        lines.append(
            f"- {name} 退出码 {v.get('exit')}，通过 {len(r.get('passed', []))}，跳过 {len(r.get('skipped', []))}，失败 {len(r.get('failed', []))}"
        )
    lines += [
        "## 风险和未完成事项",
        risks,
        "## 沉淀候选",
        lessons,
        "## 生效状态",
        "交付时尚未核实权威目标合入、发布及人的签收。",
        "候选 `" + w["candidate"] + "`",
        "批准版本 `" + w["proposal"] + "`",
    ]
    return (
        "\n\n".join(lines[:4])
        + "\n"
        + "\n".join(lines[4 : 4 + len(w["acceptance"]["items"]) + 1])
        + "\n\n"
        + "\n\n".join(lines[5 + len(w["acceptance"]["items"]) :])
        + "\n"
    )


def integration(m, w, result):
    """Summarize a change in effectiveness, without manufacturing delivery or release."""
    live = result.get("integrated") is True
    proof = w.get("integrated", {})
    reason = result.get("reason", "") or (
        "主线出现已退回的交付" if result.get("rejected_landing") else ""
    )
    signature = digest(
        [
            live,
            reason,
            proof.get("delivery"),
            proof.get("specs_to_review", []),
            proof.get("replayed", []),
        ]
    )
    if w.get("last_effectiveness") == signature:
        return None
    title = w["key"] + (" 已在目标树复验" if live else " 目标效力待核实")
    body = dict(
        target=result.get("target"),
        replayed=proof.get("replayed", []),
        integrated=live,
        reason=reason,
        release="unknown",
        specs_to_review=proof.get("specs_to_review", []),
        correction_required=bool(w.get("correction_required")),
    )
    rid, r = initial(m, "integration", w, body, title)
    r.update(body=body, path="aidev-meta:state.json#reports/" + rid)
    w["last_effectiveness"] = signature
    return rid
