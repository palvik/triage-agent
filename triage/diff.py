"""Parse a unified git diff into hunks."""
from __future__ import annotations

import re

from pydantic import BaseModel

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$")


class Hunk(BaseModel):
    """One hunk of a unified diff: file, old/new line ranges and the body lines."""
    file: str  # repo-relative path on the new side (old side if the file was deleted)
    old_start: int
    old_len: int
    new_start: int
    new_len: int
    header: str = ""  # text after the second @@, usually the enclosing class/method
    lines: list[str] = []  # hunk body, each line with its ' ', '-', '+' prefix

    @property
    def id(self) -> str:
        """Stable id, e.g. path/File.java@@-112,12+109,7: what the verdict cites as suspected_hunk."""
        return f"{self.file}@@-{self.old_start},{self.old_len}+{self.new_start},{self.new_len}"

    @property
    def new_end(self) -> int:
        """Last line of the hunk on the new side (inclusive)."""
        return self.new_start + max(self.new_len, 1) - 1

    def contains_new_line(self, line: int) -> bool:
        """True if a line number of the new (= executed) code falls inside this hunk's range."""
        return self.new_start <= line <= self.new_end

    def text(self) -> str:
        """The hunk as diff text: the @@ header line and the body."""
        head = f"@@ -{self.old_start},{self.old_len} +{self.new_start},{self.new_len} @@ {self.header}".rstrip()
        return "\n".join([head, *self.lines])


def parse_diff(text: str) -> list[Hunk]:
    """All hunks of a unified diff (git diff output), with the file path of each."""
    hunks: list[Hunk] = []
    old_path = new_path = None
    current: Hunk | None = None
    old_left = new_left = 0  # body lines still expected in the current hunk
    for line in text.splitlines():
        if current is not None and (old_left > 0 or new_left > 0):
            # inside a hunk body: counters decide, so a removed "-- x" line is never read as "--- " header
            current.lines.append(line)
            tag = line[:1]
            if tag == "-":
                old_left -= 1
            elif tag == "+":
                new_left -= 1
            elif tag != "\\":
                old_left -= 1
                new_left -= 1
            continue
        if current is not None and line.startswith("\\"):
            current.lines.append(line)  # "\ No newline at end of file" after the last body line
            continue
        if line.startswith("diff --git "):
            current, old_path, new_path = None, None, None
        elif line.startswith("--- "):
            old_path, current = _strip_prefix(line[4:]), None
        elif line.startswith("+++ "):
            new_path, current = _strip_prefix(line[4:]), None
        elif m := _HUNK_RE.match(line):
            path = new_path or old_path
            if path is None:
                raise ValueError(f"hunk without file header: {line}")
            current = Hunk(
                file=path,
                old_start=int(m.group(1)),
                old_len=int(m.group(2)) if m.group(2) is not None else 1,
                new_start=int(m.group(3)),
                new_len=int(m.group(4)) if m.group(4) is not None else 1,
                header=m.group(5).strip(),
            )
            old_left, new_left = current.old_len, current.new_len
            hunks.append(current)
    return hunks


def _strip_prefix(path: str) -> str | None:
    """File path from a ---/+++ line without the a/ or b/ prefix; None for /dev/null."""
    path = path.strip().split("\t", 1)[0]
    if path == "/dev/null":
        return None
    if path.startswith(("a/", "b/")):
        return path[2:]
    return path
