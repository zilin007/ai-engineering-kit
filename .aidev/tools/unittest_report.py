"""Run unittest discovery and publish framework case IDs to AIDEV_REPORT."""

import argparse
import inspect
import json
import os
import sys
import unittest
from pathlib import Path


class CaseResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = set()
        self.passed = set()
        self.duplicate = False
        self.files = {}

    def startTest(self, test):
        super().startTest(test)
        if test.id() in self.started:
            self.duplicate = True
            print(f"重复的用例 ID {test.id()}", file=sys.stderr)
        self.started.add(test.id())
        try:
            # GetTempPath on Windows can return the 8.3 spelling of the
            # working directory. Compare only canonical absolute paths.
            root = Path.cwd().resolve(strict=True)
            source = Path(inspect.getsourcefile(test.__class__)).resolve(strict=True)
            self.files[test.id()] = source.relative_to(root).as_posix()
        except (TypeError, OSError, ValueError):
            pass

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.add(test.id())

    def report(self):
        # A subTest has no independently selectable test method. Attribute
        # any failure or skip to its enclosing case. Fixture errors also
        # appear here, even when startTest was never reached.
        def case_id(test):
            return getattr(test, "test_case", test).id()

        failed = {case_id(t) for t, _ in self.errors + self.failures}
        failed.update(case_id(t) for t in self.unexpectedSuccesses)
        skipped = {case_id(t) for t, _ in self.skipped + self.expectedFailures}
        return {
            "files": {
                k: v
                for k, v in self.files.items()
                if k in self.passed | failed | skipped
            },
            "passed": sorted(self.passed - failed - skipped),
            "failed": sorted(failed),
            # An unexpected success is not a failing assertion. A failure
            # combined with a skipped subTest is likewise inconclusive.
            "errors": sorted(
                {case_id(t) for t, _ in self.errors}
                | {case_id(t) for t in self.unexpectedSuccesses}
                | (failed & skipped)
            ),
            "skipped": sorted(skipped - failed),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-s", "--start-directory", default=".")
    parser.add_argument("-p", "--pattern", default="test*.py")
    parser.add_argument("-t", "--top-level-directory")
    args = parser.parse_args()
    target = os.environ.pop("AIDEV_REPORT", "")
    if not target:
        parser.error("请设置 AIDEV_REPORT 为本次运行的报告路径")
    path = Path(target).absolute()
    sys.path.insert(0, os.getcwd())
    suite = unittest.TestLoader().discover(
        args.start_directory, args.pattern, args.top_level_directory
    )
    result = unittest.TextTestRunner(resultclass=CaseResult, verbosity=2).run(suite)
    report = result.report()
    if result.duplicate:
        return 2
    path.write_text(json.dumps(report, ensure_ascii=False) + "\n", encoding="utf-8")
    if not report["passed"] and not report["failed"]:
        print("没有实际执行的用例", file=sys.stderr)
    return int(not report["passed"] or not result.wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
