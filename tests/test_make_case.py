"""tools/make_product_case.py --full, with a fake Gradle (no build, no network)."""
import importlib.util
import json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "make_product_case", Path(__file__).resolve().parent.parent / "tools" / "make_product_case.py")
maker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(maker)

FAILED = '<failure type="java.lang.AssertionError" message="boom"/>'


def write_report(folder, cls, failed_tests=()):
    """A JUnit report with one passed test and the given failed ones, as Gradle writes it (with the host name)."""
    folder.mkdir(parents=True, exist_ok=True)
    cases = '<testcase classname="x.%s" name="ok()"/>' % cls
    for test in failed_tests:
        cases += f'<testcase classname="x.{cls}" name="{test}">{FAILED}</testcase>'
    (folder / f"TEST-x.{cls}.xml").write_text(
        f'<testsuite name="x.{cls}" tests="{1 + len(failed_tests)}" failures="{len(failed_tests)}" errors="0" '
        f'skipped="0" hostname="MY-PC">{cases}</testsuite>', encoding="utf-8")


@pytest.fixture
def built_case(tmp_path):
    """A built case abc123456 with one failed test in results/ and an empty worktree."""
    case = tmp_path / "abc123456"
    write_report(case / "results", "FixTest", ["bug()"])
    (tmp_path / "_worktrees" / "abc123456").mkdir(parents=True)
    meta = {"case_id": "abc123456", "expected_category": "PRODUCT", "tests_run": {"": ["x.FixTest"]},
            "failures": [{"class": "x.FixTest", "test": "bug()"}], "usable": True}
    (case / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    return case


def fake_gradle(monkeypatch, reports):
    """Replace run_gradle: it writes `reports` {class: failed tests} into the worktree. Returns the recorded args."""
    calls = []

    def run(wt, args, log_path):
        calls.append(args)
        for cls, failed in reports.items():
            write_report(wt / "build" / "test-results" / "test", cls, failed)

    monkeypatch.setattr(maker, "run_gradle", run)
    return calls


def test_full_run_is_saved_next_to_the_short_one(monkeypatch, built_case):
    calls = fake_gradle(monkeypatch, {"FixTest": ["bug()"], "OtherTest": ["alsoBroken()"], "GreenTest": []})
    before = json.loads((built_case / "metadata.json").read_text(encoding="utf-8"))
    short_report = (built_case / "results" / "TEST-x.FixTest.xml").read_bytes()

    maker.add_full_run(built_case.parent, "abc123456")

    assert ":test" in calls[0] and "--rerun" in calls[0] and "--tests" not in calls[0]
    assert len(list((built_case / "results-full").glob("*.xml"))) == 3
    assert (built_case / "results" / "TEST-x.FixTest.xml").read_bytes() == short_report
    after = json.loads((built_case / "metadata.json").read_text(encoding="utf-8"))
    full = after.pop("full_run")
    assert after == before  # the answer key itself does not change
    assert full["totals"] == {"tests": 5, "failures": 2, "errors": 0, "skipped": 0}
    assert full["extra_failures"] == ["x.OtherTest#alsoBroken()"]


def test_full_run_hides_the_machine_name(monkeypatch, built_case):
    fake_gradle(monkeypatch, {"FixTest": ["bug()"], "GreenTest": []})
    maker.add_full_run(built_case.parent, "abc123456")
    for report in (built_case / "results-full").glob("*.xml"):
        text = report.read_text(encoding="utf-8")
        assert "MY-PC" not in text and 'hostname="localhost"' in text


def test_second_full_run_replaces_the_first(monkeypatch, built_case):
    fake_gradle(monkeypatch, {"FixTest": ["bug()"], "GoneTest": ["flaky()"]})
    maker.add_full_run(built_case.parent, "abc123456")
    fake_gradle(monkeypatch, {"FixTest": ["bug()"]})
    maker.add_full_run(built_case.parent, "abc123456")
    assert [p.name for p in (built_case / "results-full").glob("*.xml")] == ["TEST-x.FixTest.xml"]


def test_broken_build_keeps_the_previous_full_run(monkeypatch, built_case):
    fake_gradle(monkeypatch, {"FixTest": ["bug()"]})
    maker.add_full_run(built_case.parent, "abc123456")
    before = (built_case / "metadata.json").read_bytes()
    fake_gradle(monkeypatch, {})  # Gradle stops before the tests: no new reports
    with pytest.raises(SystemExit, match="no reports"):
        maker.add_full_run(built_case.parent, "abc123456")
    assert (built_case / "metadata.json").read_bytes() == before
    assert len(list((built_case / "results-full").glob("*.xml"))) == 1


def test_full_run_needs_the_worktree(built_case):
    (built_case.parent / "_worktrees" / "abc123456").rmdir()
    with pytest.raises(SystemExit, match="no worktree"):
        maker.add_full_run(built_case.parent, "abc123456")
