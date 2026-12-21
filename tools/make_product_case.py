"""Build a PRODUCT golden case from a real WireMock bug-fix commit.

Idea: take a fix commit that changed main code AND tests, put back the buggy
main code (from the parent commit) but keep the fix's tests. The tests that
fail are real product-bug failures with a known cause (the reverted hunks).

Usage (PowerShell, from C:\\dev\\my\\naya-final-project\\triage-agent):
    python tools\\make_product_case.py ca32b117f
    python tools\\make_product_case.py 8939df930 fec249424
Options:
    --repo   path to the wiremock clone     (default ..\\wiremock)
    --cases  where to put the cases         (default cases)
    --no-run prepare the worktree only, do not run Gradle

Each case gets its own git worktree (the main clone is never touched) and a
folder cases/<sha>/ with: change.diff, metadata.json, results/*.xml, gradle.log
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

IS_WIN = os.name == "nt"


def git(repo, *args, check=True):
    """Run git in `repo` and return stdout; exit with git's stderr on failure when check is set."""
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and r.returncode != 0:
        sys.exit(f"git {' '.join(args)} failed:\n{r.stderr}")
    return r.stdout


def module_of(path):
    """'wiremock-core/src/test/java/...' -> ('wiremock-core', 'src/test/java/...')."""
    for kind in ("src/main/", "src/test/"):
        i = path.find(kind)
        if i >= 0:
            return path[:i].rstrip("/"), path[i:]
    return None, path


def gradle_project(module):
    """Gradle path prefix of a module: '' -> ':', 'wiremock-core' -> ':wiremock-core:'."""
    return ":" if not module else ":" + module.replace("/", ":") + ":"


def test_fqn(rel):
    """'src/test/java/com/x/FooTest.java' -> 'com.x.FooTest'."""
    p = rel[len("src/test/java/"):] if rel.startswith("src/test/java/") else None
    return p[:-5].replace("/", ".") if p and p.endswith(".java") else None


def parse_results(xml_dir):
    """Totals and failed tests of all TEST-*.xml in a folder (for metadata.json)."""
    failures, totals = [], {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for f in sorted(Path(xml_dir).glob("TEST-*.xml")):
        root = ET.parse(f).getroot()
        for k in totals:
            totals[k] += int(root.get(k, 0))
        for tc in root.iter("testcase"):
            for kind in ("failure", "error"):
                el = tc.find(kind)
                if el is not None:
                    failures.append({
                        "class": tc.get("classname"), "test": tc.get("name"), "kind": kind,
                        "type": el.get("type"), "message": (el.get("message") or "")[:300],
                    })
    return totals, failures


def make_case(repo, cases_dir, sha, run):
    """Build cases/<sha>/ from one fix commit: worktree with the buggy main code, the fix's tests, run, save."""
    full = git(repo, "rev-parse", sha).strip()
    short = full[:9]
    subject = git(repo, "log", "-1", "--format=%s", full).strip()
    # First-parent diff works for plain and merge commits (merged PRs).
    files = [f for f in git(repo, "diff", "--name-only", full + "^1", full).splitlines() if f]
    main_files = [f for f in files if "/src/main/" in "/" + f]
    test_files = [f for f in files if "/src/test/" in "/" + f and f.endswith(".java")]
    if not main_files or not test_files:
        print(f"[{short}] skip: needs both main and test changes ({subject})")
        return

    # Absolute paths: `git -C <repo> worktree add <path>` resolves a relative path against the repo.
    case = Path(cases_dir).resolve() / short
    wt = Path(cases_dir).resolve() / "_worktrees" / short
    case.mkdir(parents=True, exist_ok=True)
    if not wt.exists():
        wt.parent.mkdir(parents=True, exist_ok=True)
        git(repo, "worktree", "add", "--detach", str(wt), full)
    # Put the buggy main code back, keep the fix's tests.
    git(wt, "checkout", full + "^1", "--", *main_files)
    # The change under test = fixed -> buggy (what a "bad PR" would look like).
    (case / "change.diff").write_text(git(repo, "diff", full, full + "^1", "--", *main_files),
                                      encoding="utf-8")

    by_module = {}
    for f in test_files:
        mod, rel = module_of(f)
        fqn = test_fqn(rel)
        if fqn:
            by_module.setdefault(mod, []).append(fqn)

    meta = {
        "case_id": short, "commit": full, "subject": subject,
        "expected_category": "PRODUCT",
        "buggy_files": main_files, "tests_run": by_module,
    }
    if run:
        gradlew = str(wt / ("gradlew.bat" if IS_WIN else "gradlew"))
        cmd = [gradlew, "--continue", "-x", "jacocoTestReport"]
        for mod, classes in by_module.items():
            cmd.append(gradle_project(mod) + "test")
            for c in classes:
                cmd += ["--tests", c]
        print(f"[{short}] running: {' '.join(cmd[1:])}")
        with open(case / "gradle.log", "w", encoding="utf-8", errors="replace") as log:
            subprocess.run(cmd, cwd=wt, stdout=log, stderr=subprocess.STDOUT, shell=IS_WIN)
        res = case / "results"
        res.mkdir(exist_ok=True)
        for mod in by_module:
            src = wt / (mod or ".") / "build" / "test-results" / "test"
            for x in src.glob("TEST-*.xml"):
                shutil.copy2(x, res / x.name)
        totals, failures = parse_results(res)
        meta.update({"totals": totals, "failures": failures, "usable": bool(failures)})
        status = f"{len(failures)} failing tests" if failures else "NO failures -> not usable"
        print(f"[{short}] {subject}\n        {totals} -> {status}")
    (case / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False),
                                        encoding="utf-8")


def main():
    """Build a case for each commit given on the command line."""
    ap = argparse.ArgumentParser()
    ap.add_argument("commits", nargs="+")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[2] / "wiremock"))
    ap.add_argument("--cases", default="cases")
    ap.add_argument("--no-run", action="store_true")
    a = ap.parse_args()
    for sha in a.commits:
        make_case(a.repo, a.cases, sha, run=not a.no_run)


if __name__ == "__main__":
    main()
