"""Parse Java stack traces as written into JUnit XML reports."""
from __future__ import annotations

import re

from pydantic import BaseModel

# "at java.base/java.util.zip.GZIPInputStream.<init>(GZIPInputStream.java:81)"
# "at com.example.Foo$Bar.lambda$baz$3(Foo.java:12)"
# "at com.example.Gen.call(Unknown Source)" / "(Native Method)"
_FRAME_RE = re.compile(
    r"^\s*at\s+"
    r"(?:[\w.\-]+(?:@[\w.\-]+)?/)?"  # optional module prefix: java.base/ or app//
    r"(?P<cls>[\w.$]+)\.(?P<method>[\w$<>]+)"
    r"\((?P<file>[^:()]*)(?::(?P<line>\d+))?\)"
)
_CAUSED_BY_RE = re.compile(r"^\s*(?:Caused by|Suppressed):\s*")

WIREMOCK_PACKAGES = ("com.github.tomakehurst.wiremock.", "org.wiremock.")


class Frame(BaseModel):
    """One "at ..." line of a stack trace."""
    cls: str  # fully qualified, may contain $ for nested classes
    method: str
    file: str | None = None  # "Foo.java", None for "Native Method" / "Unknown Source"
    line: int | None = None
    section: int = 0  # 0 = the thrown exception, 1 = first "Caused by", ...

    @property
    def outer_cls(self) -> str:
        """Class without nested parts: Foo$Bar -> Foo."""
        return self.cls.split("$", 1)[0]

    @property
    def package(self) -> str:
        """Package of the class."""
        return self.outer_cls.rpartition(".")[0]

    @property
    def source_path(self) -> str | None:
        """Package path + file name, e.g. com/github/.../StreamSources.java (suffix of the repo path)."""
        if not self.file or not self.file.endswith(".java"):
            return None
        pkg = self.package.replace(".", "/")
        return f"{pkg}/{self.file}" if pkg else self.file

    def is_wiremock(self) -> bool:
        """True for WireMock's own code (com.github.tomakehurst.wiremock, org.wiremock)."""
        return self.cls.startswith(WIREMOCK_PACKAGES)

    def short(self) -> str:
        """class.method(File.java:line), as in the trace without the module prefix."""
        loc = f"{self.file}:{self.line}" if self.line is not None else (self.file or "?")
        return f"{self.cls}.{self.method}({loc})"


def parse_frames(trace: str) -> list[Frame]:
    """All "at ..." frames of a stack trace, tagged with their cause section."""
    frames: list[Frame] = []
    section = 0
    for raw in trace.splitlines():
        if _CAUSED_BY_RE.match(raw):
            section += 1
            continue
        m = _FRAME_RE.match(raw)
        if not m:
            continue
        file = m.group("file") or None
        if file in ("Native Method", "Unknown Source"):
            file = None
        frames.append(
            Frame(
                cls=m.group("cls"),
                method=m.group("method"),
                file=file,
                line=int(m.group("line")) if m.group("line") else None,
                section=section,
            )
        )
    return frames


_MORE_RE = re.compile(r"^\s*\.\.\. \d+ more\s*$")


def shorten_trace(trace: str, test_class: str | None = None, max_frames: int = 20, max_line: int = 300,
                  max_header_lines: int = 10) -> str:
    """A stack trace a developer can read in a bug report.

    Per section (the exception, then each "Caused by"/"Suppressed"): the message lines, cut to max_header_lines
    lines of max_line chars, then the frames down to the test's own frame (test_class, nested classes included);
    the frames below it (reflection, JUnit, Gradle) and frames past max_frames become "... N more".
    """
    test_outer = test_class.split("$", 1)[0] if test_class else None
    out: list[str] = []
    header_lines = frames = dropped = 0
    reached_test = False

    def flush() -> None:
        nonlocal dropped
        if dropped:
            out.append(f"\t... {dropped} more")
            dropped = 0

    for raw in trace.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if not line or _MORE_RE.match(line):
            continue
        m = _FRAME_RE.match(line)
        if m is None:  # a message line, or the start of a new section
            if _CAUSED_BY_RE.match(line) or frames or dropped:
                flush()
                header_lines = frames = 0
                reached_test = False
            header_lines += 1
            if header_lines <= max_header_lines:
                out.append(line if len(line) <= max_line else line[:max_line] + " ... (cut)")
            elif header_lines == max_header_lines + 1:
                out.append("... (message cut)")
            continue
        if reached_test or frames >= max_frames:
            dropped += 1
            continue
        out.append(line)
        frames += 1
        if test_outer and m.group("cls").split("$", 1)[0] == test_outer:
            reached_test = True
    flush()
    return "\n".join(out)
