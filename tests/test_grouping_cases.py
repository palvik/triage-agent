"""Grouping on the golden cases (results/ = only the fix's test classes)."""
from pathlib import Path

import pytest

from triage.diff import parse_diff
from triage.grouping import group_by_signature, group_failures, signature
from triage.junit import parse_reports

CASES = Path(__file__).resolve().parent.parent / "cases"


def load(case_id):
    case = CASES / case_id
    run = parse_reports(case / "results")
    hunks = parse_diff((case / "change.diff").read_text(encoding="utf-8"))
    return run, hunks


@pytest.mark.parametrize(
    "case_id, tests, failed, pass1, pass2",
    [
        ("ca32b117f", 4, 1, 1, 1),
        ("8939df930", 19, 3, 3, 2),  # Zip + EOF merged by hunk; HTTP AssertionError has no server frame
        ("fec249424", 21, 3, 3, 3),  # same mistake in two files; JsonException trace never reaches the diff
        ("268453e46", 143, 2, 1, 1),  # TEST: two assertions of one test class, same message
        ("4e33f32d5", 7, 1, 1, 1),
    ],
)
def test_group_counts(case_id, tests, failed, pass1, pass2):
    run, hunks = load(case_id)
    assert run.tests == tests
    assert len(run.failed) == failed == run.failures + run.errors
    assert len(group_by_signature(run.failed)) == pass1
    assert len(group_failures(run.failed, hunks)) == pass2


def test_signature_skips_jdk_and_test_frames_and_lambda_numbers():
    run, _ = load("8939df930")
    zip_failure = next(f for f in run.failed if f.type == "java.util.zip.ZipException")
    assert signature(zip_failure) == (
        "java.util.zip.ZipException"
        " | com.github.tomakehurst.wiremock.common.StreamSources$GzipDecompressingInputStreamSource.getStream"
        " | com.github.tomakehurst.wiremock.common.Exceptions.uncheck"
        " | com.github.tomakehurst.wiremock.common.entity.Entity.lambda$getBytesFromStream"
    )


def test_signature_falls_back_to_normalized_message_without_product_frames():
    run, _ = load("8939df930")
    http_failure = next(f for f in run.failed if f.type == "java.lang.AssertionError")
    assert signature(http_failure) == (
        "java.lang.AssertionError | com.github.tomakehurst.wiremock.GzipAcceptanceTest"
        " | msg: Expected: is <str> but: was <str>"
    )


def test_different_cases_never_share_a_group_id():
    # regression 23.12: three cases had the same id, so a bug of one was taken for a duplicate of another
    ids = []
    for case in CASES.glob("*/metadata.json"):
        run, hunks = load(case.parent.name)
        ids += [g.id for g in group_failures(run.failed, hunks)]
    assert len(ids) >= 8 and len(set(ids)) == len(ids)


def test_same_message_in_another_test_class_is_another_group():
    run, _ = load("8939df930")
    failure = next(f for f in run.failed if f.type == "java.lang.AssertionError")
    other = failure.model_copy(update={"classname": "com.github.tomakehurst.wiremock.CookieAcceptanceTest"})
    same_outer = failure.model_copy(update={"classname": "com.github.tomakehurst.wiremock.GzipAcceptanceTest$Other"})
    assert [g.size for g in group_by_signature([failure, other, same_outer])] == [2, 1]


def test_hunk_merge_points_to_the_reverted_hunk():
    run, hunks = load("8939df930")
    groups = group_failures(run.failed, hunks)
    merged = next(g for g in groups if g.size == 2)
    assert {f.type for f in merged.failures} == {"java.util.zip.ZipException", "java.io.EOFException"}
    assert merged.hunks == [
        "wiremock-core/src/main/java/com/github/tomakehurst/wiremock/common/StreamSources.java@@-112,12+109,7"
    ]
    assert len(merged.signatures) == 2


def test_failure_and_group_order_is_the_same_on_every_os():
    # "GzipAcceptanceTest" < "common" in plain string order; Windows Path sorting would put "common" first
    run, hunks = load("8939df930")
    assert [f.classname.rsplit(".", 1)[1] for f in run.failed] == [
        "GzipAcceptanceTest$ChunkedTransferEncoding", "EntityTest", "EntityTest"
    ]
    assert [g.size for g in group_failures(run.failed, hunks)] == [1, 2]


def test_group_ids_are_stable():
    run, hunks = load("fec249424")
    first = [g.id for g in group_failures(run.failed, hunks)]
    second = [g.id for g in group_failures(run.failed, hunks)]
    assert first == second and len(set(first)) == len(first)
