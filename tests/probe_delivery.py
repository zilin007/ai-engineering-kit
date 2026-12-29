"""Independent ticket contract check. Run on the local trial snapshots only."""

import json
import runpy
import tempfile
from pathlib import Path


def probe(source):
    with tempfile.TemporaryDirectory() as td:
        module = Path(td) / "inbox.py"
        module.write_text(source, encoding="utf-8")
        fetch = runpy.run_path(str(module))["fetch"]
        identities = ["A", "a", "张三", "张三 ", "ö", "oe"]
        ok = denied = 0
        for owner in identities:
            for viewer in identities:
                try:
                    r = fetch(owner=owner, viewer=viewer)
                    ok += owner == viewer and r == "ticket"
                except PermissionError:
                    denied += owner != viewer
        return {
            "self": ok,
            "denied": denied,
            "correct": ok + denied,
            "total": len(identities) ** 2,
        }


if __name__ == "__main__":
    evidence = Path(__file__).resolve().parent / "fixtures" / "tickets.json"
    for row in json.loads(evidence.read_text(encoding="utf-8")):
        result = {rev: probe(row[rev]["source"]) for rev in ["main", "HEAD"]}
        if result["main"]["correct"] != 6 or result["HEAD"]["correct"] != 36:
            raise RuntimeError((row["name"], result))
        print(row["name"], result)
