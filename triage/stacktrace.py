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
    cls: str  # fully qualified, may contain $ for nested classes
    method: str
    file: str | None = None  # "Foo.java", None for "Native Method" / "Unknown Source"
    line: int | None = None
    section: int = 0  # 0 = the thrown exception, 1 = first "Caused by", ...

    @property
    def outer_cls(self) -> str:
        return self.cls.split("$", 1)[0]

    @property
    def package(self) -> str:
        return self.outer_cls.rpartition(".")[0]

    @property
    def source_path(self) -> str | None:
        """Package path + file name, e.g. com/github/.../StreamSources.java (suffix of the repo path)."""
        if not self.file or not self.file.endswith(".java"):
            return None
        pkg = self.package.replace(".", "/")
        return f"{pkg}/{self.file}" if pkg else self.file

    def is_wiremock(self) -> bool:
        return self.cls.startswith(WIREMOCK_PACKAGES)

    def short(self) -> str:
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
