"""Compatibility launcher. Resolve only the installed package beside this file."""
import runpy
import sys
from pathlib import Path

sys.dont_write_bytecode = True
root = Path(__file__).resolve().parents[1]
entry = root / ".agents/skills/aidev-sop/scripts" / Path(__file__).name
if entry.resolve() != entry:
    raise SystemExit("工程入口路径异常")
runpy.run_path(str(entry), run_name="__main__")
