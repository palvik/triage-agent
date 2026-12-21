"""Parse Gradle JUnit XML reports (TEST-*.xml) into failures."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from pydantic import BaseModel

from triage.stacktrace import Frame, parse_frames


class Failure(BaseModel):
    """One failed or errored test from a JUnit XML report."""
    classname: str  # e.g. com.github.tomakehurst.wiremock.GzipAcceptanceTest$ChunkedTransferEncoding
    name: str  # e.g. acceptsGzippedRequest()
    kind: str  # "failure" (assertion) or "error" (unexpected exception)
    type: str | None  # exception class
    message: str | None
    stack_trace: str
    frames: list[Frame]
    report: str  # report file name
    system_out: str = ""
    system_err: str = ""

    @property
    def test_id(self) -> str:
        """Class#method(), the id used in prompts, bugs and the golden set."""
        return f"{self.classname}#{self.name}"


class TestRun(BaseModel):
    """Totals of a test run and its failed tests."""
    __test__ = False  # not a pytest test class

    tests: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    failed: list[Failure] = []


def parse_report(path: Path) -> TestRun:
    """Read one JUnit XML file (a <testsuite> or <testsuites>) into a TestRun."""
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    run = TestRun()
    for suite in suites:
        run.tests += int(suite.get("tests", 0))
        run.failures += int(suite.get("failures", 0))
        run.errors += int(suite.get("errors", 0))
        run.skipped += int(suite.get("skipped", 0))
        out = (suite.findtext("system-out") or "").strip()
        err = (suite.findtext("system-err") or "").strip()
        for tc in suite.iter("testcase"):
            for kind in ("failure", "error"):
                for el in tc.findall(kind):
                    trace = el.text or ""
                    run.failed.append(
                        Failure(
                            classname=tc.get("classname", ""),
                            name=tc.get("name", ""),
                            kind=kind,
                            type=el.get("type"),
                            message=el.get("message"),
                            stack_trace=trace,
                            frames=parse_frames(trace),
                            report=path.name,
                            system_out=out,
                            system_err=err,
                        )
                    )
    return run


def parse_reports(results_dir: Path) -> TestRun:
    """Merge all TEST-*.xml reports of one run.

    Reports are read in plain string order of their file names: sorting Path objects is case-insensitive on
    Windows and case-sensitive on Linux, which would give a different failure (and group) order per OS.
    """
    total = TestRun()
    for path in sorted(Path(results_dir).glob("TEST-*.xml"), key=lambda p: p.name):
        run = parse_report(path)
        total.tests += run.tests
        total.failures += run.failures
        total.errors += run.errors
        total.skipped += run.skipped
        total.failed.extend(run.failed)
    return total
