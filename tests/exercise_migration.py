"""Optional exercise against the original V5 release. Runs in temporary local repositories only."""

import hashlib
import io
import json
import os
import subprocess as sp
import sys
import tempfile
import zipfile
from pathlib import Path

new = Path(__file__).resolve().parents[1]
archive = (
    Path(sys.argv[1]) if len(sys.argv) > 1 else new.parent / "ai-engineering-kit-v5.zip"
)
if not archive.is_file():
    raise SystemExit("Supply the original V5 kit archive as the first argument")
image = archive.read_bytes()
if (
    hashlib.sha256(image).hexdigest()
    != "4554baa2060ff964c28306ea83fa4d1859a12d3e5e3bc00ebbfcc37bb29b8ddc"
):
    raise SystemExit(
        "Expected the original V5.0.0 zip used for this migration exercise"
    )
if not __debug__:
    raise SystemExit("Assertions are required for the migration exercise")
env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
env.update(
    GIT_CONFIG_NOSYSTEM="1",
    GIT_CONFIG_GLOBAL=os.devnull,
    GIT_ALLOW_PROTOCOL="file",
    PYTHONUTF8="1",
)


def run(*args, at=None):
    x = sp.run(
        [str(a) for a in args],
        capture_output=True,
        cwd=at,
        encoding="utf-8",
        check=False,
        env=env,
        timeout=45,
    )
    if x.returncode:
        print(x.stdout[-900:], x.stderr)
        raise ValueError(args)
    return x.stdout


with tempfile.TemporaryDirectory(prefix="中文 文件 ") as temp:
    root = Path(temp)
    with zipfile.ZipFile(io.BytesIO(image)) as z:
        z.extractall(root)
    old = next(root.rglob("install.py"))
    for i, (provider, private) in enumerate(
        (("git", False), ("github", True), ("gitlab", False), ("gitlab", True))
    ):
        repo = root / ("应用 " + str(i))

        def git(*args, repo=repo):
            return run(
                "git",
                "-c",
                "core.autocrlf=false",
                "-c",
                "user.name=Kit",
                "-c",
                "user.email=a@example.invalid",
                "-c",
                "commit.gpgsign=false",
                *args,
                at=repo,
            )

        ci = ["--ci"] if provider != "git" else []
        repo.mkdir()
        (repo / "AGENTS.md").write_bytes("本仓库的团队约定\r\n".encode())
        if i == 3:
            (repo / ".gitlab-ci.yml").write_text(
                "existing:\n  script: echo preexisting\n"
            )
        git("init", "-q", "-b", "main")
        run(
            sys.executable,
            "-B",
            old,
            repo,
            "--provider",
            provider,
            *ci,
            *(["--private-skills"] if private else []),
        )
        proj = repo / ".aidev/project.json"
        before = json.loads(proj.read_bytes())
        before["ready"] = True
        proj.write_text(json.dumps(before, indent=2))
        (repo / ".aidev/baseline.json").write_text('{"checks":"preexisting baseline"}')
        pre = repo / ".aidev/changes/20261220-旧流程"
        pre.mkdir(parents=True)
        (pre / "request.json").write_text("{}")
        (pre / "plan.json").write_text('{"approval":{"version":"legacy"}}')
        git("add", "-A")
        git("commit", "-qm", "existing")

        def upgrade(*args, repo=repo):
            return run(sys.executable, "-B", new / "upgrade.py", repo, *args)

        upgrade(*ci)
        assert not git("status", "--porcelain")
        upgrade(*ci, "--apply")
        assert json.loads(proj.read_bytes())["project_id"] == before["project_id"]
        assert not json.loads(proj.read_bytes())["ready"]
        assert list(repo.rglob("SKILL.md")) == [
            repo / before["skills"] / "aidev-sop/SKILL.md"
        ]
        status = json.loads(
            run(sys.executable, "-B", ".aidev/flow.py", "status", at=repo)
        )
        assert status["migration"]["active"] == ["20261220-旧流程"]
        assert status["phase"] == "bootstrap"
        upgrade("--rollback")
        assert not git("status", "--porcelain"), git("status", "--porcelain")
        assert json.loads(proj.read_bytes()) == before
        print(
            provider, "private" if private else "native", "actual V5 roundtrip passed"
        )
