"""Generate a summary or explicitly query a trusted HTTPS API."""

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[4]

HOSTS = ("github", "gitlab")

SHA = r"[0-9a-f]{40}(?:[0-9a-f]{24})?"
SEGMENT = r"[A-Za-z0-9_.-]+"
OBJECTS = {"github": ("issues", "pull"), "gitlab": ("-/issues", "-/merge_requests")}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def path_ok(path):
    return all(
        re.fullmatch(SEGMENT, part) and part not in (".", "..")
        for part in path.split("/")
    )


def parse_url(url):
    require(
        isinstance(url, str)
        and url.isascii()
        and re.fullmatch(r"https://[A-Za-z0-9._:/-]+", url),
        "请使用不带凭据、锚点和参数的完整 HTTPS 地址",
    )
    parts = urlsplit(url)
    require(
        parts.hostname
        and re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]+)?", parts.netloc)
        and parts.port != 0,
        "平台主机或端口无效",
    )
    require(not parts.path or path_ok(parts.path[1:]), "路径无效，请移除末尾斜杠")
    return parts


def workflow_file(cfg):
    name = cfg.get("workflow", "aidev.yml")
    require(
        isinstance(name, str)
        and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.ya?ml", name),
        "workflow 应为 GitHub Actions 工作流的 YAML 文件名",
    )
    return name


def validate_platform(platform):
    require(isinstance(platform, dict), "请配置 platform")
    mode, primary = platform.get("mode"), platform.get("primary")
    require(
        mode in (*HOSTS, "both", "git")
        and (primary in HOSTS if mode == "both" else primary == mode),
        "请指定唯一主平台",
    )
    for provider in HOSTS:
        cfg = platform.get(provider)
        require(isinstance(cfg, dict), "请配置 " + provider)
        parse_url(cfg.get("url"))
        if provider == "github":
            workflow_file(cfg)
        repo = cfg.get("repo")
        require(
            isinstance(repo, str)
            and (
                not repo
                or (
                    path_ok(repo)
                    and "/" in repo
                    and (provider == "gitlab" or repo.count("/") == 1)
                )
            ),
            "repo 应为完整的命名空间和项目路径",
        )


def validate_issues(issues):
    require(isinstance(issues, list), "issues 应为完整工单 URL 数组")
    for item in issues:
        parts = parse_url(item)
        require(
            re.fullmatch(
                r"/[^/]+/[^/]+/issues/[1-9][0-9]*|/(?:[^/]+/){2,}-/issues/[1-9][0-9]*",
                parts.path,
            ),
            "只接受完整的 Issue 链接",
        )
    require(len(issues) == len(set(issues)), "工单链接重复")


def endpoint(platform, url, change=False):
    parse_url(url)
    for provider in HOSTS:
        if platform["mode"] not in (provider, "both"):
            continue
        cfg = platform[provider]
        base, repo = cfg["url"], cfg["repo"]
        if not repo:
            continue
        kind = OBJECTS[provider][change]
        marker = f"{base}/{repo}/{kind}/"
        number = url.removeprefix(marker)
        if not re.fullmatch(r"[1-9][0-9]*", number):
            continue
        if provider == "github":
            api = (
                "https://api.github.com"
                if base == "https://github.com"
                else base + "/api/v3"
            )
            project = api + "/repos/" + repo
            path = "pulls" if change else "issues"
        else:
            project = base + "/api/v4/projects/" + quote(repo, safe="")
            path = kind[2:]
        return provider, project, f"{project}/{path}/{number}"
    raise ValueError("未关联到已配置的平台、仓库或对象类型")


class DenyRedirect(HTTPRedirectHandler):
    """Never forward a platform token or follow a redirected API request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if fp is not None:
            fp.close()
        raise ValueError("平台 API 不允许重定向")


def get_json(url, provider, allowed):
    # Use the environment HTTPS proxy and normal certificate validation.
    parts = urlsplit(url)
    require(parts.scheme == "https" and parts.netloc in allowed, "未授权 API 主机")
    headers = {"Accept": "application/json", "User-Agent": "aidev-readonly"}
    token = os.environ.get(provider.upper() + "_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(url, headers=headers, method="GET")
    with build_opener(DenyRedirect()).open(req, timeout=10) as response:
        require(response.status == 200, "非成功响应")
        payload = response.read(2_000_001)
        require(len(payload) <= 2_000_000, "超出读取限制")
        return json.loads(payload)


UNAVAILABLE = (
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    OSError,
    http.client.HTTPException,
)


def query_change(platform, url, allowed, head, key=None, expected_base=None):
    provider, project, api = endpoint(platform, url, True)
    if not allowed:
        return "离线，头提交和 CI 未核实"
    try:
        obj = get_json(api, provider, allowed)
        actual = obj["head"]["sha"] if provider == "github" else obj["sha"]
        require(re.fullmatch(SHA, actual), "头提交未知")
        if actual != head:
            return f"过期或不一致，平台头 {actual}，本地 HEAD {head}，不沿用 CI"
        if key and not re.search(
            r"(?<![\w-])" + re.escape(key) + r"(?![\w-])",
            " ".join(str(obj.get(f) or "") for f in ("title", "description", "body")),
        ):
            return f"头一致，缺少 {key} 引用，关联未核实"
        if provider == "github":
            if expected_base and obj["base"]["sha"] != expected_base:
                return "过期，目标与本地需求基线不一致"
            runs = get_json(
                project
                + f"/actions/workflows/{workflow_file(platform[provider])}/runs?event=pull_request&head_sha="
                + head,
                provider,
                allowed,
            )["workflow_runs"]
            # One commit can be the head of multiple PRs with different bases.
            number = int(api.rsplit("/", 1)[-1])
            matches = [
                (run, pr)
                for run in runs
                for pr in run["pull_requests"]
                if pr["number"] == number
            ]
            require(matches, "找不到对应 PR 的流水线")
            run, pr = max(
                matches,
                key=lambda pair: (pair[0]["run_number"], pair[0].get("run_attempt", 1)),
            )
            if run["head_sha"] != head or pr["base"]["sha"] != obj["base"]["sha"]:
                return "过期，流水线与请求中的源头或目标提交不一致"
            status = run.get("conclusion") or run["status"]
            report = "actions/runs"
        else:
            if expected_base:
                branch = quote(obj["target_branch"], safe="")
                tip = get_json(
                    f"{project}/repository/branches/{branch}", provider, allowed
                )["commit"]["id"]
                if (
                    tip != expected_base
                    or obj["diff_refs"]["base_sha"] != expected_base
                ):
                    return "过期，GitLab 最新目标分支、需求基线与 MR 差异基点不一致"
            run = obj["head_pipeline"]
            if run["sha"] != head:
                return "过期或合成结果，流水线提交与当前 MR 源头不一致"
            require(run["source"] == "merge_request_event", "非 MR 流水线")
            status = run["status"]
            report = "-/pipelines"
        require(re.fullmatch(r"[a-z_]{1,32}", status), "CI 状态未知")
        cfg = platform[provider]
        link = f"{cfg['url']}/{cfg['repo']}/{report}/{int(run['id'])}"
        prefix = (
            "头一致，目标与需求基线一致"
            if expected_base
            else "头一致，目标基线未核实，仅展示历史运行"
        )
        return f"{prefix}，CI {status}，{link}，审批和可合并性未核实"
    except UNAVAILABLE:
        return "头提交或 CI 未知，检查权限、限流、最新提交与网络"


def query_issue(platform, url, allowed):
    try:
        provider, _, api = endpoint(platform, url)
    except ValueError:
        return "历史或外部链接，未关联当前项目"
    if not allowed:
        return "离线，平台状态未核实"
    try:
        issue = get_json(api, provider, allowed)
        require("pull_request" not in issue, "该编号为 PR")
        status = issue["state"]
        require(status in ("open", "opened", "closed", "locked"), "工单状态未知")
        return status
    except UNAVAILABLE:
        return "未知，核对允许的主机、权限、限流和网络"


def git(root, *args):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    require(
        not result.returncode, f"Git {args[0]} 失败，请确认仓库、目标分支和完整历史"
    )
    return result.stdout.decode().strip()


def auth_platform(c):
    provider = c["provider"]
    require(provider in HOSTS, "本地 Git 不具备受信平台身份核验能力")
    platform = dict(mode=provider, primary=provider, **c["hosts"])
    validate_platform(platform)
    return platform


def independent(c, proof, actor, owners, head, expected_base=None):
    """Check a current PR/MR for a separately authorized, human review. No writes."""
    platform = auth_platform(c)
    provider, project, api = endpoint(platform, proof, True)
    require(re.fullmatch(SHA, head), "需要已提交的实现版本")
    host = urlsplit(api).netloc
    # The repository does not get to select the destination for a private token.
    require(
        host == os.getenv("AIDEV_API_HOST"),
        "独立核验需由可信会话显式授权对应 API 主机 AIDEV_API_HOST",
    )
    aliases = {
        str(name).strip().casefold()
        for name in owners
        if isinstance(name, str) and name.strip()
    }
    identity = actor.strip().casefold()
    reviewers = c["hosts"][provider].get("reviewers")
    require(
        isinstance(reviewers, list)
        and identity
        and identity in {n.strip().casefold() for n in reviewers},
        "复核人不在受保护配置中的平台账号白名单",
    )
    require(identity not in aliases and aliases, "缺少真实执行者或实施者不能独立复核")

    def read(uri):
        return get_json(uri, provider, {host})

    try:
        obj = read(api)
        if provider == "github":
            require(
                obj["state"] == "open" and not obj.get("draft"),
                "必须是打开且非草稿的 PR",
            )
            require(
                obj["base"]["ref"] == c["target"]
                and obj["head"]["sha"] == head
                and (not expected_base or obj["base"]["sha"] == expected_base),
                "PR 目标分支或当前提交不一致",
            )
            require(
                obj["user"]["login"].casefold() != identity,
                "提交请求本人不能作独立复核人",
            )
            reviews = read(api + "/reviews?per_page=100")
            require(
                isinstance(reviews, list) and len(reviews) < 100,
                "复核记录过多，不能假定最后一页完整",
            )
            decisions = [
                r
                for r in reviews
                if r["user"]["login"].casefold() == identity
                and r["state"] not in ("COMMENTED", "PENDING")
            ]
            require(decisions, "缺少该账号的有效审阅")
            last = max(decisions, key=lambda r: (r["submitted_at"], int(r["id"])))
            require(
                last["state"] == "APPROVED"
                and last["commit_id"] == head
                and type(last["user"]["id"]) is int
                and last["user"]["id"] > 0
                and last["user"]["id"] != obj["user"].get("id")
                and last["user"]["type"] == "User",
                "未找到对应当前提交的真实独立同意",
            )
            evidence = {
                "review_id": last["id"],
                "submitted_at": last["submitted_at"],
                "account_id": last["user"]["id"],
                "base": obj["base"]["sha"],
            }
            latest = read(api)
            require(
                latest["state"] == "open"
                and not latest.get("draft")
                and latest["base"]["ref"] == c["target"]
                and latest["user"].get("id") == obj["user"].get("id")
                and latest["user"]["login"].casefold()
                == obj["user"]["login"].casefold()
                and latest["head"]["sha"] == head
                and latest["base"]["sha"] == obj["base"]["sha"],
                "PR 复核期间提交已变化",
            )
        else:
            require(
                obj["state"] == "opened"
                and not obj.get("draft")
                and obj["sha"] == head
                and (not expected_base or obj["diff_refs"]["base_sha"] == expected_base)
                and obj["target_branch"] == c["target"],
                "MR 未打开、是草稿或分支版本有变化",
            )
            require(
                obj["author"]["username"].casefold() != identity,
                "提交请求本人不能作独立复核人",
            )
            # GitLab approval rows are MR-wide, not commit-scoped. Require reset on push
            # and the current MR diff head both before and after the approval read.
            policy = read(project + "/approvals")
            require(
                policy["reset_approvals_on_push"] is True
                and policy["merge_requests_author_approval"] is False
                and policy["merge_requests_disable_committers_approval"] is True,
                "需禁止作者和提交者批准、开启推送后重审并回读项目策略",
            )
            reviews = read(api + "/approvals")
            require(
                reviews["approved"] is True and reviews["approvals_left"] == 0,
                "MR 仍未满足审批要求",
            )
            actors = [
                r["user"]
                for r in reviews["approved_by"]
                if r["user"]["username"].casefold() == identity
            ]
            require(
                len(actors) == 1
                and type(actors[0]["id"]) is int
                and actors[0]["id"] > 0
                and actors[0]["id"] != obj["author"].get("id")
                and actors[0]["state"] == "active"
                and not actors[0].get("bot"),
                "未找到有效平台复核人",
            )
            latest = read(api)
            require(
                latest["state"] == "opened"
                and not latest.get("draft")
                and latest["author"].get("id") == obj["author"].get("id")
                and latest["author"]["username"].casefold()
                == obj["author"]["username"].casefold()
                and latest["sha"] == head
                and latest["diff_refs"] == obj["diff_refs"]
                and latest["diff_refs"]["head_sha"] == head
                and latest["target_branch"] == c["target"],
                "MR 复核期间版本已变",
            )
            if expected_base:
                branch = quote(c["target"], safe="")
                current = read(project + "/repository/branches/" + branch)
                require(current["commit"]["id"] == expected_base, "MR 权威目标已前移")
            evidence = {
                "account_id": actors[0]["id"],
                "approval_scope": "current MR, reset on push",
                "base": latest["diff_refs"]["base_sha"],
            }
        return {
            "provider": provider,
            "actor": actor,
            "head": head,
            "proof": proof,
            **evidence,
        }
    except (
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        OSError,
        http.client.HTTPException,
    ) as err:
        raise ValueError("无法核实独立审批，检查平台权限和能力，禁止自行批准") from err


def merged(c, proof, head, allowed):
    """Mapping evidence only. Delivery still needs target behavior and feedback checks."""
    platform = auth_platform(c)
    provider, _, api = endpoint(platform, proof, True)
    require(re.fullmatch(SHA, head), "来源版本无效")
    obj = get_json(api, provider, allowed)
    if provider == "github":
        require(
            obj["merged"] is True
            and obj["base"]["ref"] == c["target"]
            and obj["head"]["sha"] == head,
            "PR 记录与给定版本或目标不一致",
        )
        target = obj["merge_commit_sha"]
    else:
        require(
            obj["state"] == "merged"
            and obj["target_branch"] == c["target"]
            and obj["sha"] == head,
            "MR 记录与给定版本或目标不一致",
        )
        target = (
            obj.get("merge_commit_sha") or obj.get("squash_commit_sha") or obj["sha"]
        )
    require(re.fullmatch(SHA, target), "合入记录缺少目标提交")
    return {
        "provider": provider,
        "proof": proof,
        "head": head,
        "integration_commit": target,
        "scope": "平台映射，仅供核对目标树，尚未证明行为生效",
    }


def describe(args, parser):
    require(re.fullmatch(r"[0-9]{8}-[\w-]+", args.id), "无效的需求目录")
    folder = ROOT / ".aidev" / "changes" / args.id
    record = json.loads((folder / "plan.json").read_bytes())
    require(record["key"] == args.id, "需求与目录不符")
    cfg = json.loads((ROOT / ".aidev/project.json").read_bytes())
    head = git(ROOT, "rev-parse", "HEAD")
    issues = record.get("issues", [])
    validate_issues(issues)
    if args.command == "summary":
        print(f"## {args.id}  · {cfg['provider']} · {head}")
        print("目标", record["goal"])
        for ac in record["criteria"]:
            print(
                "-",
                ac["id"],
                ac.get("text", ac.get("expected")),
                ac.get("case", "无自动用例"),
            )
        print("工单", " ".join(issues) or "未关联")
        print("审批、合并、发布及实际生效必须分开查证。")
        return
    allowed = set(args.allow_host)
    if args.online != bool(allowed):
        parser.error("--online 及 --allow-host 必须同时指定")
    platform = auth_platform(cfg)
    if args.command == "merged":
        require(allowed, "核实合入映射需要明确在线权限")
        print(
            json.dumps(merged(cfg, args.change, args.head, allowed), ensure_ascii=False)
        )
        return
    for url in issues:
        print(url, query_issue(platform, url, allowed))
    if args.change:
        endpoint(platform, args.change, True)
        print(
            args.change,
            query_change(
                platform, args.change, allowed, head, args.id, record.get("base")
            ),
        )
    elif not issues:
        print("无关联工单或请求，无法查询")


def main():
    p = argparse.ArgumentParser(description="生成说明，在线只读查询需显式授权")
    commands = p.add_subparsers(required=True, dest="command")
    for action in ("summary", "query", "merged"):
        cmd = commands.add_parser(action)
        cmd.add_argument("id")
        if action != "summary":
            cmd.add_argument(
                "--change", required=action == "merged", help="完整 PR 或 MR 地址"
            )
            cmd.add_argument("--online", action="store_true")
            cmd.add_argument(
                "--allow-host",
                action="append",
                default=[],
                help="可信 API 主机及可选端口",
            )
        if action == "merged":
            cmd.add_argument("--head", required=True, help="提交 PR/MR 的版本完整 SHA")
    args = p.parse_args()
    try:
        describe(args, p)
    except UNAVAILABLE as exc:
        p.error(f"缺少有效配置、事件字段或仓库文件，{exc}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    main()
