"""A host-driven event loop. No model calls, arbitrary shell input or implicit publication."""

from pathlib import Path
import care
import engine
import governance
import reports
from common import (
    branch,
    digest,
    filled,
    git,
    now,
    oid,
    read_state,
    remote,
    require,
    safe,
    target,
)


def instructions(c, book, action):
    """Resolve trusted procedures only from the pinned contract, never work input."""
    package = safe(Path(c["skills"]) / book["skill"])
    rule = book["actions"][action]
    refs = rule["references"]
    sections = [safe(package / ref).read_text(encoding="utf-8-sig") for ref in refs]
    require(all(section.strip() for section in sections), "当前工程规程内容为空")
    return dict(
        skill=book["skill"],
        skill_file=(package / "SKILL.md").as_posix(),
        lifecycle=rule["lifecycle"],
        executor=rule["executor"],
        references=refs,
        standards=governance.for_action(action),
        instructions="\n\n".join(sections),
    )


def followups(meta, state, work, action, user, intent):
    """Rebuild obligations from durable facts. Never create a second mutable queue."""
    if intent == "maintenance":
        work = None
    if intent in ("pause", "cancel", "consult") or (
        work and (work.get("cancelled") or work.get("pause", {}).get("kind") == "user")
    ):
        return []
    pending = []
    if (
        work
        and action
        in ("approve", "report", "wait-target", "wait-evidence", "stop", "unblock")
        and engine.holds(work, user)
        and state["branch"] == work["branch"]
    ):
        level = state["recovery_level"]
        if level == "diverged":
            pending.append(dict(action="recover", id=work["id"]))
        elif level == "working":
            pending.append(
                dict(
                    action="checkpoint",
                    id=work["id"],
                    reason="先在授权内核实并保存关联文件",
                )
            )
        elif (
            level == "local_saved"
            and state.get("shared_mode")
            and not work.get("pause")
        ):
            pending.append(
                dict(action="sync", id=work["id"], reason="本机提交尚未在共享端核实")
            )
        elif work.get("closed") and work.get("checkpoint", {}).get("head") == oid(
            "HEAD"
        ):
            pending.append(dict(action="release", id=work["id"]))
    for key in state.get("target_checks", []):
        pending.append(dict(action="integrate", id=key))
    for key in state.get("corrections", []) if intent != "maintenance" else []:
        pending.append(dict(action="correction", id=key))
    hint = state.get("maintenance")
    if hint and intent != "maintenance":
        pending.append(
            dict(intent="maintenance", action=hint["action"], reason=hint["reason"])
        )
    held = set()
    for key, effect in meta["effects"].items():
        if (
            intent == "maintenance"
            and meta["reports"][effect["rid"]]["kind"] == "delivery"
        ):
            continue
        if effect["state"] in ("planned", "unknown"):
            pending.append(
                dict(
                    action="reconcile-send",
                    rid=effect["rid"],
                    key=key,
                    channel=effect["channel"],
                )
            )
        if effect["state"] in ("planned", "unknown", "shown", "confirmed"):
            held.add(effect["rid"])
    for rid, report in meta["reports"].items():
        if intent == "maintenance" and report["kind"] == "delivery":
            continue
        if rid not in held and not meta.get("receipts", {}).get(rid):
            pending.append(dict(action="report", rid=rid, kind=report["kind"]))
    return pending


def execute(api, c, book, key, user, params):
    intent = params.get("intent", "resume")
    require(
        intent
        in (
            "consult",
            "resume",
            "new",
            "maintenance",
            "feedback",
            "decision",
            "pause",
            "cancel",
            "unblock",
            "reopen",
        ),
        "不支持该意图",
    )
    submission = params.get("submit")
    require(
        submission is None or type(submission) is dict, "submit 需要一个专项结果对象"
    )
    trigger = params.get("trigger", {})
    require(
        type(trigger) is dict and (not trigger or intent == "maintenance"),
        "仅维护事件可提供触发上下文",
    )
    if intent == "consult" or params.get("readonly") is True:
        require(submission is None and not trigger, "只读请求不得同时携带写入动作")
        _, m = read_state(c)
        view = api.status(c, m, book, key, user)
        audit = (
            api.once(c, book, "care-audit", None, {}, user, None)
            if c["ready"] and target(c)
            else {}
        )
        return dict(
            terminal=True,
            action="answer",
            intent="consult",
            view=view,
            audit=audit,
            completed=[],
            wake="新请求",
            next_kind="done",
            submit_allowed=False,
            required_followups=[],
            **instructions(c, book, "answer"),
        )
    if remote(c):
        api.once(c, book, "refresh", None, {}, user, None)
    steps = []
    notices = []
    seen = set()
    event = params.get("event_id")
    if event is not None:
        require(filled(event) and len(event) <= 240, "无效事件标识")
    require(intent != "new" or filled(params.get("title")), "新需求要提供 title")
    initial_report = None
    if submission is not None:
        require(
            filled(submission.get("ticket")) and type(submission.get("data")) is dict,
            "提交上次返回的 ticket 和本次 data",
        )
        _, record = read_state(c)
        old = record.get("operations", {}).get(submission["ticket"])
        if old:
            require(
                old["input"] == digest(submission["data"]),
                "同一票据已用于不同内容，先核对原结果",
            )
            return dict(
                terminal=True,
                duplicate=True,
                next_kind="continue",
                submit_allowed=False,
                required_followups=[],
                id=old.get("work"),
                intent="maintenance"
                if old["action"].startswith("care-")
                or (old["action"] == "feedback" and not old.get("work"))
                else "resume",
                receipt=old,
                action="resume",
                wake="上次写入已生效，立即用原工作 id 无 submit 重读 cycle",
                completed=[],
            )
    if event and intent == "new":
        _, record = read_state(c)
        work = record.get("requests", {}).get(digest(event))
        if work:
            require(work["title"] == params["title"], "同一需求事件标题不一致")
            key = work["id"]
            intent = "resume"
    # Each automatic action must change a controlling fact or leave this turn.
    for _ in range(book["cycle"]["limit"]):
        _, meta = read_state(c)
        state = api.status(c, meta, book, key, user)
        rev = meta["rev"]
        work = meta["work"].get(state.get("id"))
        action = state["action"]
        body = {}
        subject = state.get("id")
        terminal = action in book["cycle"]["stops"]
        note = state["reason"]
        wake = state.get("wake")
        attachment = {}
        if c.get("ready"):
            s = care.schedule(c)
            attachment["health"] = care.health(meta.get("care", {}), s)
            if trigger:
                care.verify_origin(meta.get("care", {}), s, trigger, user)
        can_run = False
        if action in ("first-commit", "baseline"):
            require(submission is None, "请先按接入规程建立基线")
        elif state.get("pending_new") and intent in ("resume", "new"):
            subject = state["pending_new"]["id"]
            if branch() == "aidev/" + subject:
                action = "recover-new"
                note = "恢复本机中断的草稿，原批准仍为空"
                terminal = False
            else:
                action = "recover"
                terminal = True
                note = "发现未完成的新建操作，请先在原工作树核实有无对应分支，保留现场"
        elif intent == "feedback":
            action = "feedback"
            subject = None
            note = "核对真实来源、报告版本与对应判据。逐条登记，不自行推断用户拒绝。"
            terminal = False
        elif intent in ("pause", "cancel", "unblock", "reopen") and work:
            action = intent
            terminal = False
            note = "按用户真实授权及现场证据处理，保留旧决定"
            if work["branch"] != branch() or state["action"] == "restore":
                action = "restore"
            elif not engine.holds(work, user):
                action = "claim"
        elif intent == "new":
            action = "new"
            subject = params["title"]
            terminal = False
            note = "查重、读取项目和相关知识后形成方案。提供计划字段，不代填人的批准。"
            attachment["active"] = state["available"]
        elif intent == "maintenance" or (
            intent == "resume" and not work and action == "discover" and not key
        ):
            subject = None
            if state["target_checks"]:
                action = "integrate"
                subject = state["target_checks"][0]
                note = "核实主线的实际提交与冻结行为"
            elif state["corrections"] and intent != "maintenance":
                action = "correction"
                subject = state["corrections"][0]
                note = "已合入项有未解决的阻断。关联原工作，形成纠正方案。"
                attachment["issues"] = reports.pending(meta, meta["work"][subject])
            else:
                hint = state["maintenance"]
                action = hint.get("action", "discover")
                note = hint.get("reason", "本轮无待执行维护")
                if action == "care-register":
                    attachment["schedule"] = care.schedule(c)
                elif action in ("care-publish", "care-finish"):
                    active = meta["care"]["active"]
                    if active["expires"] <= care.stamp():
                        action = "care-scan"
                        trigger = dict(trigger, takeover=active["id"])
                    elif active["owner"] != user:
                        action = "stop"
                        note = "其他客户端持有维护窗口，不接管"
                        wake = active["expires"]
                    else:
                        origin = care.verify_origin(meta["care"], s, trigger, user)
                        require(
                            active["origin"] == origin
                            and active["event"] == care.event_key(s, trigger, origin),
                            "不能抢占另一维护事件",
                        )
                        attachment["window"] = care.draft(active)
                elif action == "discover" and trigger and "care-scan" not in steps:
                    action = "care-scan"
                if action == "care-scan":
                    body = trigger
            terminal = action in book["cycle"]["stops"]
        elif (
            work
            and action
            in (
                "approve",
                "design",
                "red",
                "implement",
                "architecture",
                "verify",
                "review",
                "accept",
                "close",
                "resolve",
            )
            and target(c) != work["base"]
            and not work.get("closed")
        ):
            action = "rebase-plan"
            note = "权威目标已前移，先在授权范围内纳入最新基线，再核对受影响的判断"
            terminal = False
        elif work and action == "close" and work.get("corrects"):
            previous = meta["work"][work["corrects"]]
            unresolved = [
                i
                for i in reports.pending(meta, previous)
                if i.get("correction") != work["id"]
                or i.get("correction_candidate") != work.get("candidate")
            ]
            if unresolved:
                action = "link-correction"
                note = "逐条关联已复验的原意见，未覆盖的项目不可声称解决"
                attachment["issues"] = unresolved
        elif action == "report":
            initial_report = api.once(c, book, "report", subject, {}, user, None)
            attachment["report"] = initial_report
            attachment["delivery_state"] = [
                v for v in meta["effects"].values() if v["rid"] == initial_report["rid"]
            ]
            note = "由当前客户端展示结果。结果未知的外发先对账，不用会话答复代签收。"
        if action == "correction":
            note = "先核实原反馈，在干净目标上按 intent=new 建立关联纠正方案，data.corrects 填原工作 id"
            attachment["corrects"] = subject
        if action == "approve" and work:
            attachment["approval_request"] = {
                "version": work["proposal"],
                "plan": work["frozen"],
                "design": work.get("design"),
            }
            terminal = True
        if (
            action
            in ("red", "implement", "architecture", "review", "accept", "resolve")
            and work
        ):
            attachment["criteria"] = work.get("frozen", {}).get("criteria", [])
        if action == "review":
            attachment["required_reviews"] = c.get("standard_reviews", [])
            attachment["candidate_paths"] = work["architecture"]["paths"]
        if action == "accept":
            attachment["observations"] = [
                dict(
                    id=r["id"],
                    status="unverified",
                    actual="",
                    consistent=False,
                    evidence=r.get("case", ""),
                )
                for r in attachment["criteria"]
            ]
        if action in ("restore", "claim") and state.get("recovery_level") == "diverged":
            action = "recover"
            terminal = True
            note = "最新断点或共享分支不一致，保留本机和远端现场，不回退到较旧版本"
            wake = "核实原工作区和共享断点"
        if (
            action == "claim"
            and state.get("recovery_level") == "shared_verified"
            and work["checkpoint"]["head"] != oid("HEAD")
        ):
            action = "restore"
        if action == "restore" and (
            git("status", "--porcelain")
            or (
                work.get("claim")
                and work["claim"]["until"] > now()
                and not engine.holds(work, user)
            )
        ):
            action = "recover"
            terminal = True
            note = "有未保存改动或有效写权仍在他处，保留现场"
            wake = "检查原工作树、释放或等待写权到期"
        if (
            action == "claim"
            and work.get("claim")
            and work["claim"]["until"] > now()
            and not engine.holds(work, user)
        ):
            action = "stop"
            terminal = True
            note = "原工作仍在有效认领期"
            wake = work["claim"]["until"]
        if action in book["events"]:
            wake = "专项返回新证据后立即重算" if not terminal else wake
        else:
            choice = next((r for r in book["routes"] if r["action"] == action), None)
            if choice and state["action"] != action:
                if not terminal:
                    wake = choice["wake"]
        if (
            action == "reopen"
            and state.get("local_drift")
            and not engine.holds(work, user)
        ):
            action = "claim"
        if action == "propose":
            try:
                engine.validate(c, engine.plan(work))
            except (ValueError, KeyError, TypeError) as err:
                attachment["missing_fields"] = str(err)
                note = "补齐实际计划并重新进入主流程"
        can_run = (
            action in book["cycle"]["automatic"]
            and "missing_fields" not in attachment
            and not terminal
        )
        if action == "stop" and not wake:
            wake = "收到新事实"
        token = digest(
            [
                c["project_id"],
                user,
                digest(book),
                trigger,
                (work or {}).get("candidate")
                if action in ("architecture", "review", "resolve", "accept")
                else None,
                intent,
                subject,
                action,
                rev,
                state.get("epoch"),
                target(c),
                event if action == "new" else None,
            ]
        )
        rule = book["actions"][action]
        next_kind = rule["executor"]
        if action == "propose" and not can_run:
            next_kind = "agent"
        elif action == "unblock" and intent != "unblock":
            next_kind = "wait"
        elif action == "discover" or (
            action == "stop"
            and state["phase"] in ("settled", "cancelled")
            and intent != "maintenance"
        ):
            next_kind = "done"
        packet = dict(
            next_kind=next_kind,
            submit_allowed=rule["submit"],
            action=action,
            id=subject,
            revision=rev,
            epoch=state.get("epoch"),
            ticket=token,
            intent=intent,
            terminal=terminal,
            reason=note,
            wake=wake,
            completed=steps,
            changes=notices,
            context=attachment,
            view=state,
        )
        if submission is not None and not can_run:
            require(
                submission["ticket"] == token,
                "当前版本、触发事件或动作已改变，丢弃旧票据后重读 cycle",
            )
            require(rule["submit"], "当前为宿主处理或等待动作")
            body = submission["data"]
            submission = None
        elif not can_run:
            packet.update(instructions(c, book, action))
            packet["required_followups"] = followups(
                meta, state, work, action, user, intent
            )
            # Checkpoints are returned even if a platform is missing. The host owns
            # file selection, human decisions, code edits, commits and external sends.
            if (
                intent != "maintenance"
                and work
                and work["branch"] == branch()
                and action not in ("recover", "stop")
            ):
                packet["persistence"] = dict(
                    clean=not git("status", "--porcelain"),
                    head=oid("HEAD"),
                    shared=state["recovery_level"] == "shared_verified",
                    level=state["recovery_level"],
                    last_shared=work.get("last_shared"),
                )
            if (
                intent != "maintenance"
                and state["maintenance"]
                and packet["required_followups"]
                and action
                in (
                    "report",
                    "approve",
                    "unblock",
                    "wait-target",
                    "wait-evidence",
                    "stop",
                )
            ):
                packet["before_return"] = dict(
                    intent="maintenance",
                    action=state["maintenance"]["action"],
                    reason=state["maintenance"]["reason"],
                )
            packet["recent_reports"] = [
                dict(rid=i, summary=r["summary"])
                for i, r in meta["reports"].items()
                if r.get("kind") != "delivery"
                and not meta.get("receipts", {}).get(i)
                and not any(
                    effect["rid"] == i and effect["state"] in ("shown", "confirmed")
                    for effect in meta["effects"].values()
                )
            ][-8:]
            if action == "approve":
                packet["context"]["approval_request"]["plan"] = engine.plan(work)
            return packet
        else:
            require(submission is None, "待办已经变化，先重读，不用过期输入驱动新动作")
        fingerprint = (action, subject, rev)
        require(fingerprint not in seen, "相同事实未产生进展，已停止")
        seen.add(fingerprint)
        require(not any(n.startswith("_") for n in body), "不接受保留参数")
        control = dict(_rev=rev, _ticket=token, _event=event)
        try:
            result = api.once(c, book, action, subject, {**body, **control}, user, None)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            if not api.checked(book, action) or not subject:
                raise
            # Do not retry identical inputs on behalf of the host. Persisted
            # failure evidence is a new fact, including after an automatic verify.
            _, after = read_state(c)
            restored = api.status(c, after, book, subject, user)
            failure = restored.get("last_failure")
            if not failure or after["rev"] <= rev or failure["action"] != action:
                raise
            blocked = restored["phase"] == "pause"
            return dict(
                terminal=blocked,
                completed=steps,
                changes=notices,
                action="unblock" if blocked else "repair",
                failed_action=action,
                verified=False,
                error_detail=str(error)[:850],
                revision=after["rev"],
                view=restored,
                reason=failure["reason"],
                id=subject,
                wake=restored["pause"]["wake"]
                if blocked
                else "修复后重新 cycle，无需重新批准原方案",
                next_kind="wait" if blocked else "agent",
                submit_allowed=False,
                required_followups=followups(
                    after,
                    restored,
                    after["work"][subject],
                    "unblock" if blocked else "repair",
                    user,
                    intent,
                ),
                **instructions(c, book, "unblock" if blocked else action),
            )

        steps.append(action)
        notices.append(
            {
                k: result[k]
                for k in (
                    "id",
                    "rid",
                    "version",
                    "target",
                    "integrated",
                    "blocked",
                    "reason",
                    "status",
                    "receipt",
                    "issue",
                    "passed",
                    "proposal",
                    "branch",
                    "commit",
                    "pending",
                    "run",
                    "key",
                    "plan",
                )
                if k in result
            }
        )
        if action in ("new", "recover-new"):
            key = result["id"]
            intent = "resume"
        elif action == "feedback":
            key = result["issue"]["work"]
            intent = "resume" if key else "maintenance"
        elif action in ("unblock", "reopen", "pause", "cancel", "approve"):
            key = subject
            intent = "resume"
        elif action == "restore":
            require(
                api.settings() == c and api.catalog(c) == book,
                "切换分支后治理规则不同，重新核实项目",
            )
            api.verify_baseline(c, book)
        elif action == "care-scan" and result.get("status") in (
            "duplicate",
            "already-covered",
            "busy",
            "incomplete",
            "pending",
        ):
            return dict(
                terminal=True,
                action="stop",
                next_kind="wait"
                if result.get("status") in ("busy", "incomplete", "pending")
                else "done",
                submit_allowed=False,
                intent=intent,
                required_followups=followups(
                    read_state(c)[1], state, None, "stop", user, intent
                ),
                completed=steps,
                changes=notices,
                reason=result.get("status"),
                context=result,
                wake="新来源、补齐历史、窗口到期或提案变化",
            )
    return dict(
        terminal=True,
        action="stop",
        next_kind="continue",
        intent=intent,
        id=key,
        submit_allowed=False,
        required_followups=[],
        completed=steps,
        changes=notices,
        reason="本轮到达安全上限，保留断点",
        wake="在同一授权内立即发起下一批，不需要用户催促",
    )
