"""Verification on trusted target trees and candidate pipelines."""

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

import guard
import governance
import reports
import verify
from common import (
    REF,
    A,
    decode,
    digest,
    git,
    load,
    now,
    oid,
    process,
    require,
    safe,
    target,
)
from engine import accept, evidence, link, plan, scope, workdir


@contextmanager
def isolated_tree(commit):
    require(oid(commit) == commit, "无效目标版本")
    cwd = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="aidev-target-") as folder:
        location = Path(folder) / "tree"
        opts = ["-c", "core.hooksPath=" + str(Path(folder) / "nohooks")]
        git(*opts, "worktree", "add", "--quiet", "--detach", location, commit)
        try:
            os.chdir(location)
            yield
        finally:
            os.chdir(cwd)
            git(*opts, "worktree", "remove", "--force", location)


def manifest(paths):
    import hashlib

    out = {}
    for name in paths:
        f = safe(name)
        if f.is_file():
            out[name] = hashlib.sha256(f.read_bytes()).hexdigest()
        else:
            out[name] = None
    return out


def landed_before(w, tip):
    """Find an actual landing, not just a matching name. Always recheck current behavior separately."""
    path = (workdir(w) / "delivery.json").as_posix()
    previous = w.get("integrated") or w.get("prior_integration") or {}
    prev = previous.get("original_target")
    if (
        prev
        and not process("merge-base", "--is-ancestor", prev, tip, fail=False).returncode
    ):
        return prev
    import hashlib
    import json

    for rev in git(
        "log", "--format=%H", "--full-history", tip, "--", path
    ).splitlines():
        obj = process("show", rev + ":" + path, fail=False)
        if obj.returncode:
            continue
        try:
            if json.loads(obj.stdout) != w["closed"]:
                continue
        except ValueError:
            continue
        for name, expected in w["architecture"]["manifest"].items():
            actual = process("show", rev + ":" + name, fail=False)
            if (
                None if actual.returncode else hashlib.sha256(actual.stdout).hexdigest()
            ) != expected:
                break
        else:
            return rev
    return None


def match_delivery(m, w, tip=None):
    p = plan(w)
    require(
        scope(w, p) == w["proposal"] == w["approval"]["version"]
        and w["review"]["approved"],
        "批准或复核不匹配",
    )
    d = load(workdir(w) / "delivery.json")
    require(
        d == w.get("closed") and d["chain"] == link(w) and d["id"] == w["id"],
        "交付链与当前提案不同",
    )
    require(
        not reports.pending(m, w) and not w.get("pause") and not w.get("cancelled"),
        "仍有阻断项",
    )
    require(
        digest(load(d["evidence"])) == d["evidence_digest"]
        and digest(safe(d["report"]).read_text(encoding="utf-8")) == d["report_digest"],
        "交付材料发生变化",
    )
    observed = manifest(w["architecture"]["paths"])
    if "modes" in w["architecture"]:
        require(
            verify.file_modes(observed) == w["architecture"]["modes"],
            "交付文件模式已变化",
        )
    changed = [f for f, h in observed.items() if w["architecture"]["manifest"][f] != h]
    if changed:
        require(
            tip
            and p["kind"] != "docs"
            and not p.get("design_change")
            and all(f in p.get("specs", []) and observed[f] for f in changed)
            and landed_before(w, tip),
            "目标不包含交付的实现、测试或资料。若等价变更需按新候选复核",
        )
    accept(w, p, w["acceptance"])
    return p


def replay(c, w, p):
    return verify.run(
        c,
        p,
        w["red"],
        consumer_checks=w["architecture"]["record"].get("consumer_checks", []),
    )


def rejected_delivery(m, w, tip):
    """Recognize an exact withdrawn receipt on the target without crediting its behavior."""
    if not tip or not w.get("superseded") or w.get("rejected_landing"):
        return None
    path = (workdir(w) / "delivery.json").as_posix()
    obj = process("show", tip + ":" + path, fail=False)
    if obj.returncode:
        return None
    try:
        receipt = decode(obj.stdout)
    except ValueError:
        return None
    if receipt in w["superseded"] and any(
        i.get("work") == w["id"]
        and i["blocking"]
        and (i["source"] == receipt["rid"] or i.get("against") == receipt["snapshot"])
        for i in m["issues"].values()
    ):
        return receipt
    return None


def integrate(c, m, w):
    tip = target(c)
    if w.get("rejected_landing"):
        return dict(
            integrated=False,
            blocked=True,
            duplicate=True,
            rejected_landing=w["rejected_landing"],
        )
    rejected = rejected_delivery(m, w, tip)
    if rejected:
        require(target(c) == tip, "核对已退回交付时目标前移")
        landing = dict(
            target=tip, rid=rejected["rid"], snapshot=rejected["snapshot"], at=now()
        )
        # A repair may have been reviewed on the original branch before the old
        # candidate landed. Preserve its evidence and require a new correction.
        if w.get("closed"):
            w["superseded"].append(w.pop("closed"))
        prior = w.pop("integrated", None)
        if prior:
            w["prior_integration"] = prior
            w.setdefault("withdrawals", []).append(
                dict(
                    previous=prior,
                    at=now(),
                    reason="目标恢复为已退回的清单",
                    target=tip,
                )
            )
        if not reports.pending(m, w):
            reports.issue(
                m,
                w,
                "已退回的旧版交付清单出现在目标，需核对并纠正",
                "aidev",
                rejected["rid"],
                observation=tip,
            )
        w.update(rejected_landing=landing, correction_required=True)
        return dict(
            integrated=False,
            blocked=True,
            correction_required=True,
            rejected_landing=landing,
            target=tip,
        )
    require(tip and w.get("closed"), "需要可靠目标及工程关闭记录")
    if w.get("integrated", {}).get("target") == tip and not reports.pending(m, w):
        return dict(integrated=True, duplicate=True, target=tip)
    try:
        with isolated_tree(tip):
            p = match_delivery(m, w, tip)
            changed_specs = [
                f
                for f, sha in manifest(w["architecture"]["paths"]).items()
                if sha != w["architecture"]["manifest"][f]
            ]
            original = landed_before(w, tip) if changed_specs else tip
            require(
                not process(
                    "merge-base", "--is-ancestor", w["base"], tip, fail=False
                ).returncode,
                "目标历史不完整或已改写",
            )
            require(load(A / "project.json") == c, "目标配置不同，请按受信目标重新核对")
            result = replay(c, w, p)
            require(
                set(result["passed"]) == {x["id"] for x in p["criteria"]},
                "目标行为未通过",
            )
        require(target(c) == tip, "验证期间目标前移")
    except (KeyError, ValueError, RuntimeError, OSError) as err:
        prior = w.pop("integrated", None)
        reason = str(err)[:520]
        if prior:
            w.setdefault("withdrawals", []).append(
                dict(previous=prior, at=now(), reason=reason, target=tip)
            )
            # A missing or invalidated input establishes loss of evidence, not an automatic rollback.
            w["prior_integration"] = prior
            m.setdefault("invalidations", {})[w["id"]] = dict(reason=reason, target=tip)
        if w.get("checked_target") == tip:
            w["integration_attempts"] = w.get("integration_attempts", 1) + 1
        else:
            w["integration_attempts"] = 1
        w.update(checked_target=tip, integration_problem=reason)
        return dict(integrated=False, blocked=True, reason=reason, target=tip)
    w["integrated"] = dict(
        target=tip,
        original_target=original,
        specs_to_review=changed_specs,
        delivery=digest(w["closed"]),
        at=now(),
        replayed=result["passed"],
    )
    w.pop("integration_problem", None)
    w.pop("integration_attempts", None)
    w.pop("prior_integration", None)
    w.pop("checked_target", None)
    m.get("invalidations", {}).pop(w["id"], None)
    if not reports.pending(m, w):
        w.pop("correction_required", None)
    if w.get("corrects"):
        original = m["work"][w["corrects"]]
        for i in reports.pending(m, original):
            if (
                i.get("correction") == w["id"]
                and i.get("correction_candidate") == w["candidate"]
                and i.get("verification")
            ):
                i.update(state="resolved", at_resolved=now(), verified=tip)
        if not reports.pending(m, original):
            original.pop("correction_required", None)
    return dict(
        integrated=True,
        target=tip,
        specs_to_review=changed_specs,
        published="unknown",
        replayed=result["passed"],
    )


def ci(c, m, base):
    require(
        base and oid(base) == base and not git("status", "--porcelain"),
        "CI 要求完整目标提交号及干净工作区",
    )
    require(
        not process("merge-base", "--is-ancestor", base, "HEAD", fail=False).returncode,
        "候选缺目标基线",
    )
    tip = oid(REF)
    head = oid("HEAD")
    info = guard.inspect(base)
    require(
        load(A / "project.json")
        == __import__("json").loads(git("show", base + ":.aidev/project.json")),
        "候选改变受信配置",
    )
    info = guard.ledger(base, info)
    if info["type"] == "maintenance":
        import care
        from tools import knowledge

        audit = care.dispatch(c, m, "care-audit", None, {"base": base}, "ci")
        require(not audit.get("errors"), "维护审计错误")
        # Maintenance changes must be observed proposals, not just arbitrary docs.
        proposals = m.get("care", {}).get("proposals", {})
        matches = [
            p
            for p in proposals.values()
            if p["commit"] == info["proposal"] and p["state"] == "proposed"
        ]
        require(
            len(matches) == 1 and not care.is_disputed(m, matches[0]),
            "维护产物未对应唯一有效提案，或仍有退回",
        )
        # The protected guard verified the ancestor, exact diff and proposal blobs.
        # Re-evaluate source hashes, dependencies and expiry against the merged tree.
        proposed = matches[0]["files"]
        for wid in matches[0].get("work", []):
            source = m["work"][wid]
            require(
                source.get("integrated")
                and not source.get("correction_required")
                and not reports.pending(m, source),
                "提案关联的交付仍须复核或纠正",
            )
        files = knowledge.tree(head)
        require(
            all(files.get(p) == ("100644", blob) for p, blob in proposed.items()),
            "提案文件或模式已变化",
        )
        cards, invalid = knowledge.inspect(
            head,
            files,
            {**care.permitted(m["care"], m), **proposed},
            care.schedule(c)["today"],
        )
        require(
            not invalid
            and not any(
                card["path"] in proposed
                and card["meta"]["state"] == "current"
                and card["reasons"]
                for card in cards.values()
            ),
            "提案卡片、来源、关联资料或复查期限已变化，需重新核实",
        )
        require(
            tip == oid(REF) and head == oid("HEAD"),
            "维护检查期间候选或协调状态发生变化",
        )
        return dict(**info, audit=audit, proposals=len(proposals))
    jobs = []
    for key in info["keys"]:
        p = load(A / "changes" / key / "plan.json")
        w = m["work"][p["id"]]
        p = match_delivery(m, w)
        governance.validate_review(c, w, w["review"].get("controls", {}))
        require(p["base"] == base, "目标已改变，应先更新基线并复核")
        jobs.append((w, p))
    # Revalidate each approved input and the union of actual changes.
    changed = set(
        git("diff", "--name-only", "--no-renames", "-z", base, "HEAD").split("\0")
    ) - {""}
    changed = {
        x for x in changed if not x.startswith((".aidev/changes/", ".aidev/reports/"))
    }
    declared = set().union(*(set(w["architecture"]["paths"]) for w, _ in jobs))
    require(declared == changed, "实际差异与交付清单有出入")
    if len(jobs) == 1:
        w, p = jobs[0]
        evidence(w, p)
        verify.architecture(c, p, w["architecture"]["record"])
    else:
        # The union has never been covered by an individual snapshot. Fail closed until
        # a separate joint review covers the exact combined tree.
        for w, p in jobs:
            replay(c, w, p)
        raise ValueError(
            "组合候选已重放各项检查，但没有绑定组合树的架构与交叉影响复核，请拆成单笔验证"
        )
    for w, p in jobs:
        require(not reports.pending(m, w), "退回待复验")
        out = replay(c, w, p)
        require(
            sorted(out["passed"]) == sorted(x["id"] for x in p["criteria"]),
            "判据未全部重放",
        )
    require(
        tip == oid(REF) and head == oid("HEAD") and not git("status", "--porcelain"),
        "执行期间发生变化，需重验",
    )
    return dict(**info, checks="replayed", release="unknown")
