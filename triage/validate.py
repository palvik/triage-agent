"""Check a verdict against the facts of the run: every cited test, frame, hunk and message must exist."""
import re

from triage.diff import Hunk
from triage.grouping import FailureGroup
from triage.verdict import Evidence, FailureVerdict

JAVA_LINE = re.compile(r"[\w$]+\.java:\d+")


def check_verdict(verdict: FailureVerdict, group: FailureGroup, hunks: list[Hunk]) -> list[str]:
    """All problems of a verdict; an empty list means the verdict is valid."""
    hunk_ids = {h.id for h in hunks}
    errors = []

    if verdict.suspected_hunk is None:
        if verdict.category == "PRODUCT":
            errors.append("category is PRODUCT but suspected_hunk is null")
    elif verdict.suspected_hunk not in hunk_ids:
        errors.append(f"suspected_hunk is not in the diff: {verdict.suspected_hunk}")

    if not verdict.evidence:
        errors.append("evidence is empty")

    for item in verdict.evidence:
        if not evidence_exists(item, group, hunk_ids):
            errors.append(f"evidence not found in the input: {item.kind} '{item.ref}'")

    return errors


def evidence_exists(item: Evidence, group: FailureGroup, hunk_ids: set[str]) -> bool:
    """True if the fact the model cites is really in the input."""
    ref = item.ref.strip()
    if not ref:
        return False
    if item.kind == "test":
        return test_exists(ref, group)
    if item.kind == "hunk":
        return ref in hunk_ids
    if item.kind == "frame":
        return frame_exists(ref, group)
    return message_exists(ref, group)


def test_exists(ref: str, group: FailureGroup) -> bool:
    """True if ref is the id of a failed test of the group."""
    for failure in group.failures:
        if failure.test_id == ref:
            return True
    return False


def frame_exists(ref: str, group: FailureGroup) -> bool:
    """True if the File.java:line cited in ref is in a stack trace of the group."""
    match = JAVA_LINE.search(ref)
    if match is None:
        return False
    cited = match.group()
    for failure in group.failures:
        for frame in failure.frames:
            if f"{frame.file}:{frame.line}" == cited:
                return True
    return False


def message_exists(ref: str, group: FailureGroup) -> bool:
    """True if ref is a quote from a failure message of the group."""
    quote = one_line(ref)
    for failure in group.failures:
        if quote in one_line(failure.message or ""):
            return True
    return False


def one_line(text: str) -> str:
    """The text with line breaks and repeated spaces replaced by single spaces."""
    return " ".join(text.split())

