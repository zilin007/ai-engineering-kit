"""Read-only, versioned knowledge over a pinned Git tree. Never reads working copies."""

from __future__ import annotations

import hashlib
import json
import math
import os
import posixpath
import re
import subprocess
from collections import Counter, defaultdict
from datetime import date

PREFIX = "<!-- aidev6 "
CARDS = ".aidev/knowledge/cards/"
DOCS = (
    ".aidev/product.md",
    ".aidev/architecture/",
    ".aidev/specs/",
    ".aidev/standards/",
    ".aidev/knowledge/",
)
FIELDS = ["title", "module", "applies", "body", "counterexample", "verify"]
CARD = dict(id="", **{key: "" for key in FIELDS}, review_on="", links=[], replaces="")


def require(test, msg):
    if not test:
        raise ValueError(msg)


def need(value, name="内容", limit=8000):
    require(
        isinstance(value, str)
        and value.strip()
        and len(value) <= limit
        and "\0" not in value,
        f"请核对{name}的实际内容与长度",
    )
    return value.strip()


def card_path(key):
    require(
        re.fullmatch(r"[\w-]{1,80}", key)
        and not re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM\d|LPT\d)", key),
        "无效卡片名",
    )
    return CARDS + key + ".md"


def git(*args, stdin=None, quiet=False):
    # Objects and exact refs only. Reject command-line options in untrusted revs at callers.
    p = subprocess.run(
        ["git", "--no-replace-objects", *args],
        input=stdin,
        check=False,
        capture_output=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"},
        timeout=120,
    )
    if p.returncode:
        if quiet:
            return ""
        raise ValueError(
            "Git " + args[0] + " 无法核实，请检查引用、权限、浅克隆或对象完整性"
        )
    return p.stdout.decode("utf-8").rstrip("\n")


def tree(head):
    result = {}
    for row in git("ls-tree", "-r", "-z", head).split("\0"):
        if row:
            props, path = row.split("\t", 1)
            mode, _, oid = props.split()
            result[path] = (mode, oid)
    return result


def read_blob(entry):
    mode, oid = entry
    require(mode in ("100644", "100755"), "不读取链接或子模块作为知识")
    require(
        int(git("cat-file", "-s", oid)) <= 2 * 1024 * 1024, "知识文档大于 2 MiB，应拆分"
    )
    return git("cat-file", "blob", oid)


def digest(x):
    return hashlib.sha256(
        json.dumps(
            x, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def render(meta, content):
    head = json.dumps(meta, ensure_ascii=False, sort_keys=True).replace(
        "--", r"\u002d\u002d"
    )
    return PREFIX + head + " -->\n" + content.rstrip() + "\n"


def file_link(meta, ref):
    # Preserve link type even after a root file disappears or a card ID
    # acquires a namesake in the tree. Older cards only supported subpaths.
    return "/" in ref or ref in meta.get("root_links", ())


def review_date(value):
    parsed = date.fromisoformat(value)
    require(value == parsed.isoformat(), "日期须为 YYYY-MM-DD")
    return parsed


def parse_card(text, path):
    first, _, body = text.partition("\n")
    require(first.startswith(PREFIX) and first.endswith(" -->"), "无受控元数据")
    m = json.loads(first[len(PREFIX) : -4])
    require(
        card_path(m["id"]) == path
        and isinstance(m["watch"], dict)
        and isinstance(m.get("modes", {}), dict)
        and ("modes" not in m or set(m["modes"]) == set(m["watch"]))
        and isinstance(m["sources"], list)
        and m["sources"]
        and all(
            re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}|card:[\w-]{1,80}", val)
            for val in m["sources"]
        )
        and type(m["links"]) is list
        and all(isinstance(val, str) for val in m["links"])
        and isinstance(m.get("root_links", []), list)
        and all(
            ref in m["links"] and ref in m["watch"] and "/" not in ref
            for ref in m.get("root_links", ())
        )
        and isinstance(m["module"], str)
        and isinstance(m["title"], str)
        and m["state"] in ("current", "retired", "superseded"),
        "卡片结构无效",
    )
    review_date(m["review_on"])
    for ref in m["links"]:
        if not file_link(m, ref):
            card_path(ref)
    for key in ("by", "replaces"):
        if m.get(key):
            card_path(m[key])
    return m, body


def inspect(head, files, published, today):
    """Resolve current state by both the target tree and confirmed publication ledger."""
    cards = {}
    bad = {}
    reachable = {}
    shallow = git("rev-parse", "--is-shallow-repository") == "true"
    for path, entry in files.items():
        if not (path.startswith(CARDS) and path.endswith(".md")):
            continue
        try:
            m, content = parse_card(read_blob(entry), path)
            reasons = []
            if m["state"] != "current":
                reasons.append(m["state"])
            if entry != ("100644", published.get(path)):
                reasons.append("unconfirmed")
            if m["review_on"] <= today:
                reasons.append("due")
            for subject, old in m["watch"].items():
                mode, oid = files.get(subject, (None, None))
                if old != oid or ("modes" in m and m["modes"][subject] != mode):
                    reasons.append("changed:" + subject)
            require(
                re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", m["as_of"]), "来源标识无效"
            )
            for rev in [m["as_of"], *m["sources"]]:
                if rev.startswith("card:"):
                    continue
                if rev not in reachable:
                    reachable[rev] = (
                        not shallow and git("merge-base", rev, head, quiet=True) == rev
                    )
                if not reachable[rev]:
                    reasons.append("history-gap")
                    break
            cards[m["id"]] = {
                "meta": m,
                "body": content,
                "reasons": reasons,
                "path": path,
            }
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            bad[path] = str(e)
    # Propagate retirement/due state through dependencies even when the card file itself is unchanged.
    while True:
        changed = False
        for card in cards.values():
            if card["reasons"]:
                continue
            for target in card["meta"]["links"]:
                if not file_link(card["meta"], target) and (
                    target not in cards or cards[target]["reasons"]
                ):
                    card["reasons"].append("dependency:" + target)
                    changed = True
                    break
        if not changed:
            return cards, bad


def serialize(operation, cid, initial, head, files, sources, subjects, today):
    """Produce new or replaced card objects. No writes before all decisions have been checked."""
    old = initial.get(cid)
    action = operation["action"]
    require(
        action in ("create", "update", "retire")
        and (old is None) == (action == "create"),
        "卡片动作与现状不符 " + cid,
    )
    if old:
        require(old["meta"]["state"] == "current", "已停用或被替代的卡片只读")
    if action == "retire":
        return {
            cid: render(
                {
                    **old["meta"],
                    "state": "retired",
                    "reason": need(operation["reason"]),
                },
                old["body"],
            )
        }
    item = operation["card"]
    require(set(item) == set(CARD) and item["id"] == cid, "卡片字段不符 " + cid)
    for f in FIELDS:
        need(item[f], f)
    require(
        review_date(item["review_on"]) > date.fromisoformat(today),
        "复查日必须在项目当地今天之后",
    )
    require(isinstance(item["links"], list), "links 需要数组")
    writes = {}
    root_links = set()
    for ref in item["links"]:
        need(ref, "关联", 500)
        is_file = (
            file_link(old["meta"], ref)
            if old and ref in old["meta"]["links"]
            else ref in files or "/" in ref or "." in ref
        )
        if is_file:
            require(
                ref in files and not ref.startswith(CARDS),
                "关联文件不存在或需通过卡片 id 引用 " + ref,
            )
            if "/" not in ref:
                root_links.add(ref)
            subjects.add(ref)
        else:
            card_path(ref)
            require(ref != cid, "不能自引用")
    supersedes = item["replaces"]
    previous_sources = set(sources)
    if supersedes:
        target = initial.get(supersedes)
        require(
            target and supersedes != cid and target["meta"]["state"] == "current",
            "找不到被替代的现行卡",
        )
        writes[supersedes] = render(
            {**target["meta"], "state": "superseded", "by": cid}, target["body"]
        )
        subjects.update(target["meta"]["watch"])
        previous_sources.update(target["meta"]["sources"])
    if old:
        subjects.update(old["meta"]["watch"])
        previous_sources.update(old["meta"]["sources"])
    meta = {key: item[key] for key in ("id", "module", "title", "links", "review_on")}
    if root_links:
        meta["root_links"] = sorted(root_links)
    meta.update(
        as_of=head,
        state="current",
        sources=sorted(previous_sources),
        watch={p: files.get(p, ("", None))[1] for p in sorted(subjects)},
        modes={p: files.get(p, (None, None))[0] for p in sorted(subjects)},
        replaces=supersedes or (old["meta"].get("replaces", "") if old else ""),
    )
    body = (
        f"# {item['title']}\n\n{item['body']}\n\n## 适用条件\n\n{item['applies']}\n\n## 反例\n\n{item['counterexample']}\n\n## 如何复验\n\n{item['verify']}\n\n## 来源\n\n"
        + "\n".join("- " + s for s in meta["sources"])
    )
    writes[cid] = render(meta, body)
    return writes


def tokenize(text):
    for word in re.findall(r"[\u3400-\u9fff]+|[A-Za-z0-9_]+", text):
        if word[0] >= "\u3400":
            yield from word
            for pos in range(len(word) - 1):
                yield word[pos : pos + 2]
        else:
            yield word.lower()
            parts = (
                re.sub("([a-z0-9])([A-Z])", r"\1 \2", word)
                .replace("_", " ")
                .lower()
                .split()
            )
            if len(parts) > 1:
                yield from parts


def index(head, files, published, today, history=False):
    """In-memory index is its own cache. No state reuse across authorization/target changes."""
    cards, bad = inspect(head, files, published, today)
    nodes = {}

    def add(path, text, state, links=(), reasons=()):
        title = re.search(r"(?m)^# (.+)$", text)
        targets = set(links)
        for ref in re.findall(r"\]\(([^)\s#]+)", text):
            if ":" not in ref and not ref.startswith("/"):
                targets.add(
                    posixpath.normpath(posixpath.join(posixpath.dirname(path), ref))
                )
        targets.discard(path)
        nodes[path] = {
            "name": title.group(1) if title else path,
            "state": state,
            "links": sorted(targets),
            "terms": dict(Counter(tokenize(text + " " + path))),
            "reasons": list(reasons),
        }

    for card in cards.values():
        meta = card["meta"]
        status = meta["state"]
        if status == "current" and card["reasons"]:
            status = "review"
        if status != "current" and not history:
            continue
        links = {p if file_link(meta, p) else card_path(p) for p in meta["links"]}
        links.update("source:" + src for src in meta["sources"])
        links.update(meta["watch"])
        links.add("module:" + meta["module"])
        for field in ("replaces", "by"):
            if meta.get(field):
                links.add(card_path(meta[field]))
        add(
            card["path"],
            card["body"] + "\n" + meta["module"],
            status,
            links,
            card["reasons"],
        )
        nodes[card["path"]].update(as_of=meta["as_of"], sources=meta["sources"])
    for path, entry in files.items():
        if path.startswith(CARDS):
            continue
        documentary = (path == DOCS[0] or path.startswith(DOCS[1:])) and path.endswith(
            ".md"
        )
        change = path.startswith(".aidev/changes/") and path.endswith(
            (
                "/plan.json",
                "/request.json",
                "/design.md",
                "/delivery.json",
                "/closed.json",
            )
        )
        if not documentary and not (change and history):
            continue
        try:
            text = read_blob(entry)
            links = set()
            if change:
                folder = posixpath.dirname(path) + "/"
                for name in ("plan.json", "design.md", "delivery.json"):
                    if folder + name in files:
                        links.add(folder + name)
                if path.endswith(("/plan.json", "/request.json")):
                    obj = json.loads(text)
                    links.update(
                        "module:" + m for m in obj.get("modules", []) if type(m) is str
                    )
                    for row in obj.get("criteria", []):
                        if isinstance(row, dict) and row.get("test_file"):
                            links.add(row["test_file"])
            historical = change or path.startswith(
                (".aidev/architecture/decisions/", ".aidev/knowledge/")
            )
            if historical and not history:
                continue
            add(path, text, "historical" if historical else "current", links)
        except (ValueError, TypeError, AttributeError) as e:
            bad[path] = str(e)
    refs = {p for data in nodes.values() for p in data["links"] if p not in nodes}
    for ref in refs:
        if ref.startswith(("module:", "source:")) or (
            ref in files and not ref.startswith(CARDS)
        ):
            add(ref, "", "reference")
            nodes[ref]["terms"] = {}
    reverse = defaultdict(set)
    for path, row in nodes.items():
        for ref in row["links"]:
            reverse[ref].add(path)
    return {
        "target": head,
        "nodes": nodes,
        "reverse": reverse,
        "warnings": bad,
        "historical": history,
    }


def search(index, query, limit=12):
    query = need(query, "检索词", 500)
    require(type(limit) is int and 1 <= limit <= 100, "结果条数 1 到 100")
    nodes = index["nodes"]
    q = Counter(tokenize(query))
    require(q, "没有可检索的词")
    df = Counter(word for row in nodes.values() for word in row["terms"])
    weight = {w: math.log((len(nodes) + 1) / (c + 1)) + 1 for w, c in df.items()}
    weighted = {w: count * weight[w] for w, count in q.items() if w in df}
    scale = math.sqrt(sum(v * v for v in weighted.values())) or 1
    matches = []
    for path, row in nodes.items():
        common = set(weighted).intersection(row["terms"])
        if not common:
            continue
        vec = {k: v * weight[k] for k, v in row["terms"].items()}
        score = (
            sum(weighted[w] * vec[w] for w in sorted(common))
            / scale
            / math.sqrt(sum(v * v for v in vec.values()))
        )
        if query.lower() in row["name"].lower():
            score += 0.4
        matches.append(
            {
                "path": path,
                "score": round(score, 5),
                "title": row["name"],
                "status": row["state"],
                "reasons": row["reasons"],
                "as_of": row.get("as_of", index["target"]),
                "sources": row.get("sources", [path]),
                "matched": sorted(common, key=lambda w: (-len(w), w))[:10],
            }
        )
    return sorted(matches, key=lambda m: (-m["score"], m["path"]))[:limit]


def graph(index, focus, depth=2):
    require(type(depth) is int and 0 <= depth <= 5, "depth 取 0 到 5")
    nodes = index["nodes"]
    if focus not in nodes:
        focus = card_path(focus)
    require(focus in nodes, "当前范围无该节点，请查完整路径、卡片键或开启 history")
    visited = {focus}
    for _ in range(depth):
        visited |= {
            x
            for name in visited
            for x in set(nodes[name]["links"]) | index["reverse"].get(name, set())
            if x in nodes
        }
        require(len(visited) <= 2000, "图过大，请缩小深度")
    return {
        name: {
            "status": nodes[name]["state"],
            "reasons": nodes[name]["reasons"],
            "as_of": nodes[name].get("as_of", index["target"]),
            "sources": nodes[name].get("sources", [name]),
            "outgoing": sorted(set(nodes[name]["links"]) & visited),
            "incoming": sorted(index["reverse"].get(name, set()) & visited),
        }
        for name in sorted(visited)
    }
