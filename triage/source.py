"""Find the source of a failed test and cut the lines around the failing line.

The test's own stack frame (e.g. `EntityTest.java:58`) gives the file and the line. The file is looked up in the
Java source roots (`**/src/<set>/java`) of a WireMock checkout; test source sets are tried first.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from triage.junit import Failure
from triage.stacktrace import Frame

LINES_BEFORE = 15  # used when the method declaration is not found
LINES_AFTER = 8
MAX_METHOD_LINES = 60  # how far up to look for the method declaration
_SKIP_DIRS = {".git", ".gradle", ".idea", "build", "out", "node_modules", "target"}
_MAX_DEPTH = 5


@lru_cache(maxsize=16)
def source_roots(source_root: str) -> tuple[Path, ...]:
    """All `src/<set>/java` folders under a checkout; test source sets first, then the rest."""
    root = Path(source_root)
    found: list[Path] = []
    for dirpath, dirnames, _ in os.walk(root):
        depth = len(Path(dirpath).relative_to(root).parts)
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and depth < _MAX_DEPTH]
        path = Path(dirpath)
        if path.name == "java" and path.parent.parent.name == "src":
            found.append(path)
            dirnames[:] = []  # no source roots inside a source root
    return tuple(sorted(found, key=lambda p: (not p.parent.name.lower().startswith("test"), str(p))))


def failing_test_frame(failure: Failure) -> Frame | None:
    """The first frame (top of the stack) that belongs to the failed test's own class."""
    outer = failure.classname.split("$", 1)[0]
    for frame in failure.frames:
        if frame.outer_cls == outer and frame.line is not None and frame.source_path:
            return frame
    return None


def find_source_file(frame: Frame, source_root: str | Path) -> Path | None:
    """The .java file of a frame under one of the source roots, or None."""
    for root in source_roots(str(source_root)):
        candidate = root / frame.source_path
        if candidate.is_file():
            return candidate
    return None


def failing_test_source(failure: Failure, source_root: str | Path) -> str | None:
    """Lines of the failed test around its failing line, numbered; the failing line is marked with '>'.

    Returns None when the trace has no frame of the test class or the file is not found.
    """
    frame = failing_test_frame(failure)
    if frame is None:
        return None
    path = find_source_file(frame, source_root)
    if path is None:
        return None
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    line = min(frame.line, len(lines))

    start = max(1, line - LINES_BEFORE)
    end = min(len(lines), line + LINES_AFTER)
    for n in range(line, max(0, line - MAX_METHOD_LINES), -1):  # walk up to the method declaration
        declaration = lines[n - 1]
        if f"{frame.method}(" in declaration:
            start = n
            while start > 1 and lines[start - 2].strip().startswith("@"):  # keep annotations like @Test
                start -= 1
            indent = len(declaration) - len(declaration.lstrip())
            for m in range(line, min(len(lines), line + MAX_METHOD_LINES) + 1):  # stop at the method's "}"
                text = lines[m - 1]
                if text.strip().startswith("}") and len(text) - len(text.lstrip()) == indent:
                    end = m
                    break
            break

    rel = path.relative_to(Path(source_root)).as_posix()
    out = [f"{rel} (failing line {frame.file}:{frame.line})"]
    for n in range(start, end + 1):
        mark = ">" if n == frame.line else " "
        out.append(f"{mark}{n:5d}| {lines[n - 1]}")
    return "\n".join(out)
