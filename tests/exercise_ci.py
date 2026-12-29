"""Run the actual bash snippets locally against an isolated Git origin. No external credentials."""

import textwrap
import sys
import subprocess
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_lifecycle import Lifecycle, ROOT

c = Lifecycle()
try:
    c.setUp()
    c.finish()
    c.git("remote", "add", "origin", str(c.r))
    env = dict(
        PATH=os.getenv("PATH"),
        HOME=str(c.r.parent),
        GIT_ALLOW_PROTOCOL="file",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        TOKEN="fixture",
        CI_PROJECT_PATH="ticket",
        CI_MERGE_REQUEST_PROJECT_PATH="ticket",
        CI_MERGE_REQUEST_TARGET_BRANCH_NAME="main",
        TARGET="main",
        BASE=c.base,
    )
    for blocked in (False, True):
        if blocked:
            c.feedback("blocking late review")
        for job in (
            "github.yml",
            "gitlab.yml",
            "trusted/github.yml",
            "trusted/gitlab.yml",
        ):
            src = (ROOT / "providers" / job).read_text(encoding="utf-8")
            if "gitlab" in job:
                runs = [textwrap.dedent(src.split("    - |\n")[-1])]
            else:
                pre, post = src.split("        run: |\n")[1:]
                runs = [
                    textwrap.dedent(pre.split("      - name:")[0]),
                    textwrap.dedent(post),
                ]
            c.git("remote", "set-url", "origin", str(c.r))
            for code in runs:
                result = subprocess.run(
                    ["bash", "-c", code],
                    cwd=c.r,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if result.returncode:
                    break
            if blocked != bool(result.returncode):
                raise RuntimeError((job, result.stdout, result.stderr))
            print(job, "blocked" if blocked else "green", result.returncode)
finally:
    c.doCleanups()
