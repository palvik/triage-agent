"""Group failures: one group = one suspected cause = at most one bug.

Pass 1 (signature, decided 13.12): exception type + `class.method` of the first N WireMock frames of the
thrown exception (skip JDK/3rd-party, test classes, JUnit/Gradle; no line numbers). If the trace has no such
frame (e.g. an HTTP acceptance test failing on an assertion), the key is type + test class +
normalized message: the message alone is too general ("Expected: is <str> but: was <str>" fits any test).

Pass 2 (hunk merge, decided 14.12, option B): groups whose stack-trace frames fall inside the same diff hunk
(new-side line range) are merged. Groups without such a frame stay as they are.
"""
from __future__ import annotations

import hashlib
import re

from pydantic import BaseModel

from triage.diff import Hunk
from triage.junit import Failure
from triage.stacktrace import Frame

DEFAULT_FRAMES = 3

# Test code inside WireMock packages: test classes and shared test fixtures.
_TEST_CLASS_RE = re.compile(r"(Test|Tests|TestCase|IT)$")
_TEST_PACKAGE_PARTS = (".testsupport",)

_LAMBDA_RE = re.compile(r"^(lambda\$.+?)\$\d+$")  # lambda$getData$2 -> lambda$getData
_GENERATED_CLS_RE = re.compile(r"\$\$Lambda.*$")  # Foo$$Lambda$123/0x... -> Foo

_MESSAGE_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r'"(?:[^"\\]|\\.)*"'), "<str>"),
    (re.compile(r"(?<![A-Za-z])'(?:[^'\\]|\\.)*'"), "<str>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<uuid>"),
    (re.compile(r"\b[a-z][a-z0-9+.-]*://\S+"), "<url>"),
    (re.compile(r"(?:[A-Za-z]:)?(?:[\\/][\w.$-]+){2,}[\\/]?"), "<path>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<hex>"),
    (re.compile(r"\d+(?:\.\d+)?"), "<n>"),
    (re.compile(r"\s+"), " "),
]
MESSAGE_KEY_LIMIT = 300


class FailureGroup(BaseModel):
    """Failures that share one cause: the unit the LLM classifies and one bug is opened for."""
    id: str
    signatures: list[str]  # one per pass-1 group that went into this group
    failures: list[Failure]
    hunks: list[str] = []  # ids of the diff hunks the group's frames point to

    @property
    def size(self) -> int:
        """Number of failed tests in the group."""
        return len(self.failures)


def is_test_frame(frame: Frame, failure: Failure | None = None) -> bool:
    """True for a frame of test code: the failing test's own class or a *Test/*IT/testsupport class."""
    outer = frame.outer_cls
    if failure is not None and outer == failure.classname.split("$", 1)[0]:
        return True
    simple = outer.rpartition(".")[2]
    return bool(_TEST_CLASS_RE.search(simple)) or any(p in frame.package for p in _TEST_PACKAGE_PARTS)


def product_frames(failure: Failure) -> list[Frame]:
    """WireMock non-test frames of the thrown exception (section 0), in stack order."""
    return [
        f for f in failure.frames if f.section == 0 and f.is_wiremock() and not is_test_frame(f, failure)
    ]


def normalize_message(message: str | None) -> str:
    """Message with volatile parts (numbers, UUIDs, paths, quoted values) replaced by placeholders."""
    text = message or ""
    for pattern, repl in _MESSAGE_RULES:
        text = pattern.sub(repl, text)
    return text.strip()[:MESSAGE_KEY_LIMIT]


def _frame_key(frame: Frame) -> str:
    """class.method of a frame without line, lambda counter or generated-class suffix."""
    cls = _GENERATED_CLS_RE.sub("", frame.cls)
    m = _LAMBDA_RE.match(frame.method)
    method = m.group(1) if m else frame.method
    return f"{cls}.{method}"


def signature(failure: Failure, n_frames: int = DEFAULT_FRAMES) -> str:
    """Grouping key: exception type + first N WireMock frames, or type + test class + message without them."""
    exc = failure.type or "<no type>"
    frames = product_frames(failure)[:n_frames]
    if frames:
        return " | ".join([exc, *(_frame_key(f) for f in frames)])
    message = failure.message or ""
    if message.startswith(exc):  # JUnit repeats the type in the message
        message = message[len(exc):].lstrip(": ")
    test_class = failure.classname.split("$", 1)[0]  # nested test classes count as their outer class
    return f"{exc} | {test_class} | msg: {normalize_message(message)}"


def _short_id(text: str) -> str:
    """8-char hash of a text: a short stable id for a group."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def group_by_signature(failures: list[Failure], n_frames: int = DEFAULT_FRAMES) -> list[FailureGroup]:
    """Pass 1. Groups keep the order of first appearance."""
    by_sig: dict[str, list[Failure]] = {}
    for failure in failures:
        by_sig.setdefault(signature(failure, n_frames), []).append(failure)
    return [FailureGroup(id=_short_id(sig), signatures=[sig], failures=fs) for sig, fs in by_sig.items()]


def hunks_for_failure(failure: Failure, hunks: list[Hunk]) -> list[Hunk]:
    """Diff hunks whose new-side range contains a frame of this failure (any frame, any cause section)."""
    found: list[Hunk] = []
    for frame in failure.frames:
        path = frame.source_path
        if path is None or frame.line is None:
            continue
        for hunk in hunks:
            if (hunk.file == path or hunk.file.endswith("/" + path)) and hunk.contains_new_line(frame.line):
                if hunk not in found:
                    found.append(hunk)
    return found


def merge_by_hunk(groups: list[FailureGroup], hunks: list[Hunk]) -> list[FailureGroup]:
    """Pass 2. Union-find over groups that share at least one hunk."""
    group_hunks = [
        list(dict.fromkeys(h.id for f in g.failures for h in hunks_for_failure(f, hunks))) for g in groups
    ]
    parent = list(range(len(groups)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[str, int] = {}
    for i, ids in enumerate(group_hunks):
        for hid in ids:
            if hid in owner:
                a, b = find(owner[hid]), find(i)
                if a != b:
                    parent[max(a, b)] = min(a, b)
            else:
                owner[hid] = i

    merged: dict[int, FailureGroup] = {}
    for i, group in enumerate(groups):
        root = find(i)
        if root not in merged:
            merged[root] = FailureGroup(id="", signatures=[], failures=[], hunks=[])
        target = merged[root]
        target.signatures.extend(group.signatures)
        target.failures.extend(group.failures)
        target.hunks.extend(h for h in group_hunks[i] if h not in target.hunks)
    for group in merged.values():
        group.id = _short_id("\n".join(sorted(group.signatures)))
    return list(merged.values())


def group_failures(
    failures: list[Failure], hunks: list[Hunk] | None = None, n_frames: int = DEFAULT_FRAMES
) -> list[FailureGroup]:
    """Pass 1, then pass 2 if a diff is given."""
    groups = group_by_signature(failures, n_frames)
    return merge_by_hunk(groups, hunks) if hunks else groups
