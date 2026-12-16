"""Tests for triage/source.py: synthetic checkouts in tmp_path + the real case worktrees when present."""
from pathlib import Path

import pytest

from triage.junit import Failure
from triage.source import failing_test_frame, failing_test_source, source_roots
from triage.stacktrace import parse_frames

CASES = Path(__file__).resolve().parent.parent / "cases"

TEST_JAVA = """package com.example;

class FooTest {

  @Test
  @Tag("x")
  void doesThing() {
    int a = 1;
    assertThat(a, is(2));
  }

  @Test
  void otherTest() {
  }
}
"""


def failure(trace: str, classname: str = "com.example.FooTest") -> Failure:
    return Failure(
        classname=classname, name="doesThing()", kind="failure", type="java.lang.AssertionError",
        message="boom", stack_trace=trace, frames=parse_frames(trace), report="TEST-x.xml",
    )


TRACE = """java.lang.AssertionError: boom
\tat org.hamcrest.MatcherAssert.assertThat(MatcherAssert.java:20)
\tat com.example.FooTest.doesThing(FooTest.java:9)
\tat java.base/java.lang.reflect.Method.invoke(Method.java:580)
"""


@pytest.fixture
def checkout(tmp_path):
    for src_set in ("main", "test"):
        (tmp_path / "core" / "src" / src_set / "java" / "com" / "example").mkdir(parents=True)
    (tmp_path / "core" / "src" / "test" / "java" / "com" / "example" / "FooTest.java").write_text(TEST_JAVA)
    (tmp_path / "build" / "src" / "test" / "java").mkdir(parents=True)  # build output must be skipped
    source_roots.cache_clear()
    return tmp_path


def test_source_roots_skip_build_and_put_test_sets_first(checkout):
    roots = [p.relative_to(checkout).as_posix() for p in source_roots(str(checkout))]
    assert roots == ["core/src/test/java", "core/src/main/java"]


def test_failing_test_frame_is_the_test_class_frame():
    frame = failing_test_frame(failure(TRACE))
    assert (frame.file, frame.line, frame.method) == ("FooTest.java", 9, "doesThing")


def test_failing_test_frame_matches_nested_test_classes():
    trace = TRACE.replace("com.example.FooTest.doesThing", "com.example.FooTest$Inner.doesThing")
    assert failing_test_frame(failure(trace, classname="com.example.FooTest$Inner")).line == 9


def test_snippet_is_the_whole_method_with_annotations_and_marked_line(checkout):
    snippet = failing_test_source(failure(TRACE), checkout)
    lines = snippet.splitlines()
    assert lines[0] == "core/src/test/java/com/example/FooTest.java (failing line FooTest.java:9)"
    assert lines[1].endswith("|   @Test") and lines[2].endswith('|   @Tag("x")')
    assert lines[-1].endswith("|   }")  # stops at the method's closing brace, not in otherTest
    assert [ln for ln in lines if ln.startswith(">")] == [">    9|     assertThat(a, is(2));"]
    assert "otherTest" not in snippet


def test_no_test_frame_or_no_file_gives_none(checkout):
    assert failing_test_source(failure("java.lang.AssertionError: boom\n"), checkout) is None
    other = TRACE.replace("FooTest", "BarTest")
    assert failing_test_source(failure(other, classname="com.example.BarTest"), checkout) is None


@pytest.mark.parametrize(
    "case_id, expected",
    [
        ("ca32b117f", {"closesTheBodyStreamOfADribbledResponse()": 161}),
        ("8939df930", {"leavesDataUnchangedWhenLabelledGzipButNotGzipped()": 58,
                       "decompressesEmptyDataLabelledGzipToEmptyData()": 67,
                       "acceptsAndLogsRequestLabelledGzipWhoseBodyIsNotGzipped()": 106}),
        ("fec249424", {"withTransformerParameterShouldAcceptANullValue()": 64,
                       "oneAcceptsANullValue()": 53,
                       "deserialisesExtraParametersWithNullValues()": 199}),
    ],
)
def test_real_cases(case_id, expected):
    worktree = CASES / "_worktrees" / case_id
    if not worktree.is_dir():
        pytest.skip("case worktree not present (rebuild with tools/make_product_case.py)")
    from triage.junit import parse_reports

    for f in parse_reports(CASES / case_id / "results").failed:
        snippet = failing_test_source(f, worktree)
        assert snippet is not None, f.test_id
        method = f.name.removesuffix("()")
        assert method + "(" in snippet
        assert f">{expected[f.name]:5d}|" in snippet
        assert snippet.rstrip().endswith("}")
