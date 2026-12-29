"""Execute reviewed vectors in disposable source copies. Not a security sandbox."""

import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and value.strip() not in (
        "",
        "-",
        "?",
        "待填",
        "TODO",
        "TBD",
    )


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def environment():
    return {
        "os": sys.platform,
        "arch": platform.machine(),
        "python": platform.python_version(),
    }


def checked(path):
    """Validate relative names, including NTFS streams, junctions and device aliases."""
    path = str(path)
    require(not re.search(r'[\x00-\x1f\\:<>"|?*]', path), f"不可移植路径 {path!r}")
    for part in path.split("/"):
        require(
            part
            and not part.endswith((" ", "."))
            and part.casefold() != ".git"
            and not re.fullmatch(
                r"con|aux|prn|nul|(?:com|lpt)[1-9]", part.split(".")[0], re.IGNORECASE
            ),
            f"路径不安全或不兼容 Windows {path}",
        )
    return path


def file_at(root, path, missing=False):
    target = root
    for part in checked(path).split("/"):
        target = target / part
        try:
            meta = target.lstat()
        except FileNotFoundError:
            if missing:
                return None
            raise ValueError(f"缺少文件 {path}") from None
        require(
            not stat.S_ISLNK(meta.st_mode)
            and not getattr(meta, "st_file_attributes", 0) & 0x400,
            f"拒绝链接或联接 {path}",
        )
    require(stat.S_ISREG(meta.st_mode), f"非常规文件或未配置子模块 {path}")
    return target


def git_env():
    return {
        **os.environ,
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }


def git(*args):
    p = subprocess.run(["git", *args], capture_output=True, check=False, env=git_env())
    require(
        p.returncode == 0, p.stderr.decode("utf-8", "replace").strip() or "Git 读取失败"
    )
    return p.stdout


def live_names():
    require(not git("ls-files", "-u"), "工作区有未解决合并冲突")
    raw = git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    paths = set(raw.decode().split("\0")) - {""}
    return [
        path
        for path in sorted(paths)
        if not path.startswith(".aidev/local/")
        and file_at(Path.cwd(), path, missing=True)
    ]


def commit_blobs(ref):
    require(
        re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", ref),
        "只接受已解析的完整 Git 版本",
    )
    records = git("ls-tree", "-rz", ref)
    blobs = {}
    for item in records.rstrip(b"\0").split(b"\0"):
        if not item:
            continue
        meta, path = item.decode().split("\t", 1)
        mode, kind, oid = meta.split()
        require(
            mode in ("100644", "100755") and kind == "blob",
            f"不能隔离重放链接或子模块 {path}",
        )
        blobs[checked(path)] = (oid, mode == "100755")
    return blobs


def _extract(blobs, destination):
    # Avoid checkout hooks, smudge filters, and archive export-ignore/subst attributes.
    with subprocess.Popen(
        ["git", "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=git_env(),
    ) as reader:
        try:
            for path, (oid, executable) in blobs.items():
                reader.stdin.write(oid.encode() + b"\n")
                reader.stdin.flush()
                header = reader.stdout.readline().decode().split()
                require(header[:2] == [oid, "blob"], f"Git blob 不可用 {path}")
                size = int(header[2])
                f = destination / path
                f.parent.mkdir(parents=True, exist_ok=True)
                with f.open("xb") as stream:
                    while size:
                        b = reader.stdout.read(min(1048576, size))
                        require(b, f"Git blob 不完整 {path}")
                        stream.write(b)
                        size -= len(b)
                require(reader.stdout.read(1) == b"\n", f"无效 Git blob {path}")
                if executable:
                    f.chmod(0o755)
        finally:
            reader.stdin.close()
            reader.stdout.close()
    require(not reader.returncode, "Git blob 提取失败")


@contextmanager
def isolated(ref=None, overlay=()):
    """Use exact commit bytes or the current worktree. Never execute checks on the user's files."""
    with tempfile.TemporaryDirectory(prefix="aidev6-") as tmp:
        dest = Path(tmp) / "tree"
        dest.mkdir()
        # These materials are outside the candidate snapshot. They must never
        # participate in discovery, imports, preparation or old-tree replay.
        excluded = (".aidev/changes/", ".aidev/reports/", ".aidev/local/")
        blobs = (
            {k: v for k, v in commit_blobs(ref).items() if not k.startswith(excluded)}
            if ref
            else {}
        )
        paths = (
            list(blobs)
            if ref
            else [p for p in live_names() if not p.startswith(excluded)]
        )
        require(
            not any(path.startswith(excluded) for path in overlay),
            "派生材料不可作为测试输入",
        )
        extras = sorted(set(overlay) - set(paths))
        require(
            len({x.casefold() for x in paths + extras}) == len(paths) + len(extras),
            "树中路径大小写冲突",
        )
        if ref:
            _extract(blobs, dest)
        for path in overlay if ref else paths:
            source = file_at(Path.cwd(), path)
            f = dest / path
            f.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source, f)
            if source.stat().st_mode & 0o111:
                f.chmod(0o755)
        yield dest, sorted(set(paths + extras))


def hashes(root, paths):
    return {p: sha(file_at(root, p)) for p in paths}


def junit(body):
    require(
        b"<!DOCTYPE" not in body.upper() and b"\x00" not in body,
        "JUnit 仅支持无 DTD 的 UTF-8 报告",
    )
    root = ET.fromstring(body)
    require(root.tag in ("testsuite", "testsuites"), "JUnit 缺少测试套件")
    for suite in root.iter():
        if suite.tag not in ("testsuite", "testsuites"):
            continue
        cases = list(suite.iter("testcase"))
        for key, value in (
            ("tests", len(cases)),
            ("failures", sum(t.find("failure") is not None for t in cases)),
            ("errors", sum(t.find("error") is not None for t in cases)),
            ("skipped", sum(t.find("skipped") is not None for t in cases)),
        ):
            require(
                key not in suite.attrib or int(suite.attrib[key]) == value,
                "JUnit 汇总与用例不符 " + key,
            )
    out = dict(passed=[], failed=[], skipped=[], errors=[], files={})
    for case in root.iter("testcase"):
        name = ".".join(x for x in [case.get("classname"), case.attrib["name"]] if x)
        require(text(case.attrib["name"]), "JUnit 缺少实际用例名")
        if case.get("file"):
            out["files"][name] = checked(case.attrib["file"])
        require(
            sum(t.tag in {"error", "failure", "skipped"} for t in case) <= 1,
            "JUnit 用例状态冲突 " + name,
        )
        tag = "passed"
        if case.find("skipped") is not None:
            tag = "skipped"
        if case.find("error") is not None:
            out["errors"].append(name)
            tag = "failed"
        if case.find("failure") is not None:
            tag = "failed"
        out[tag].append(name)
    return out


def parse_report(body, fmt):
    def unique(pairs):
        d = {}
        for name, value in pairs:
            require(name not in d, "报告字段重复 " + name)
            d[name] = value
        return d

    try:
        data = (
            junit(body)
            if fmt == "junit"
            else json.loads(body, object_pairs_hook=unique)
        )
        require(isinstance(data, dict), "用例报告格式错误")
        require(
            not data.get("failed") or "errors" in data,
            "失败报告必须单列运行错误 errors",
        )
        data.setdefault("errors", [])
        report = {}
        for field in ("passed", "failed", "skipped", "errors"):
            ids = data.get(field)
            require(
                isinstance(ids, list)
                and all(text(i) for i in ids)
                and len(ids) == len(set(ids)),
                f"报告字段无效 {field}",
            )
            report[field] = sorted(ids)
        ids = report["passed"] + report["failed"] + report["skipped"]
        require(
            len(set(ids)) == len(ids) and (report["passed"] or report["failed"]),
            "零实跑用例或 ID 重复",
        )
        require(set(report["errors"]) <= set(report["failed"]), "错误未列入失败用例")
        if "files" in data:
            require(
                isinstance(data["files"], dict)
                and all(text(v) for v in data["files"].values())
                and set(data["files"]) <= set(ids),
                "错误用例文件映射",
            )
            report["files"] = data["files"]
        return report
    except (
        ET.ParseError,
        KeyError,
        TypeError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as e:
        raise ValueError("报告损坏或格式错误") from e


def run_one(root, name, conf):
    """One report per invocation. Case data is structured, raw output remains local."""
    cmd = conf.get("argv")
    require(
        isinstance(cmd, list)
        and cmd
        and all(isinstance(x, str) and x and "\x00" not in x for x in cmd),
        f"{name} 的 argv 无效",
    )
    require(conf.get("format", "json") in ("json", "junit"), "仅支持 json 或 junit")
    timeout = conf.get("timeout", 300)
    require(
        type(timeout) is int and 1 <= timeout <= 86400, "timeout 须介于 1 至 86400 秒"
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "SYSTEMDRIVE",
            "HOMEDRIVE",
            "HOMEPATH",
            "COMSPEC",
            "WINDIR",
            "TMP",
            "TEMP",
            "TMPDIR",
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "LANG",
            "LC_ALL",
            "JAVA_HOME",
            "CARGO_HOME",
            "GOROOT",
            "DOTNET_ROOT",
            "VIRTUAL_ENV",
        }
    }
    require(isinstance(conf.get("pass_env", []), list), "pass_env 必须是环境变量名数组")
    for k in conf.get("pass_env", []):
        require(text(k) and k in os.environ, f"缺少显式允许的环境变量 {k}")
        env[k] = os.environ[k]
    report = root.parent / "result.json"
    report.unlink(missing_ok=True)
    env.update(AIDEV_REPORT=str(report), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    argv = [v.replace("@report", str(report)) for v in cmd]
    if argv[0] == "@python":
        argv[0] = sys.executable
    result = {"at": now(), "check": name, "command": digest(conf)}
    local = Path(".aidev/local/logs")
    for p in (local.parent.parent, local.parent, local):
        p.mkdir(exist_ok=True)
        require(
            not p.is_symlink()
            and not getattr(p.lstat(), "st_file_attributes", 0) & 0x400,
            "拒绝日志路径链接",
        )
    with tempfile.NamedTemporaryFile(
        prefix="run-", suffix=".log", dir=local, delete=False
    ) as log:
        try:
            proc = subprocess.run(
                argv,
                cwd=root,
                env=env,
                check=False,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as err:
            raise ValueError(
                f"{name} 环境错误或超时 {err}，日志 {Path(log.name).name}"
            ) from err
    result["exit"] = proc.returncode
    result["log_name"] = Path(log.name).name
    result["log_digest"] = sha(Path(log.name))
    if conf["kind"] in ("test", "acceptance", "consumer", "contract"):
        require(
            not report.is_symlink()
            and report.is_file()
            and report.stat().st_size <= 32 * 1024 * 1024,
            f"{name} 缺少真实用例报告或超过 32 MiB，日志 {result['log_name']}",
        )
        result["report"] = parse_report(report.read_bytes(), conf.get("format", "json"))
        require(
            (proc.returncode == 0) == (not result["report"]["failed"])
            and proc.returncode in (0, 1),
            f"{name} 执行异常或结果与退出码不符，日志 {result['log_name']}",
        )
    else:
        require(proc.returncode == 0, f"{name} 检查失败，日志 {result['log_name']}")
    return result
