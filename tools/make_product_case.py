"""Build a PRODUCT or TEST golden case from a real WireMock commit.

PRODUCT (default): take a fix commit that changed main code AND tests, put back the buggy
main code (from the parent commit) but keep the fix's tests. The tests that
fail are real product-bug failures with a known cause (the reverted hunks).

TEST (--category TEST): take a commit that changed behaviour on purpose, keep
its new main code but put back the old tests it had to update. The tests that
fail are outdated: they assert the old behaviour.

Usage (PowerShell, from C:\\dev\\my\\naya-final-project\\triage-agent):
    python tools\\make_product_case.py ca32b117f
    python tools\\make_product_case.py 8939df930 fec249424
    python tools\\make_product_case.py --category TEST 268453e46
    python tools\\make_product_case.py --full 8939df930
Options:
    --category  PRODUCT | TEST              (default PRODUCT)
    --repo   path to the wiremock clone     (default ..\\wiremock)
    --cases  where to put the cases         (default cases)
    --no-run prepare the worktree only, do not run Gradle
    --full   run the whole suite of the case's module(s) too (about 2 minutes) and save it in
             results-full/. A case that is already built keeps its results/, only the full run is added.

Each case gets its own git worktree (the main clone is never touched) and a
folder cases/<sha>/ with: change.diff, metadata.json, results/*.xml, gradle.log
(with --full also results-full/*.xml and gradle-full.log)
"""
import argparse
import json
import os
import re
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


def hide_hostname(report):
    """Replace the machine name in a JUnit report: the cases are published. Bytes, so the rest stays exact."""
    data = report.read_bytes()
    report.write_bytes(re.sub(rb'hostname="[^"]*"', b'hostname="localhost"', data))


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


def run_gradle(wt, args, log_path):
    """Run the worktree's Gradle wrapper with `args`; the output goes to `log_path`. Failing tests are expected."""
    gradlew = str(wt / ("gradlew.bat" if IS_WIN else "gradlew"))
    with open(log_path, "w", encoding="utf-8", errors="replace") as log:
        subprocess.run([gradlew, *args], cwd=wt, stdout=log, stderr=subprocess.STDOUT, shell=IS_WIN)


def module_reports(wt, module):
    """JUnit reports that Gradle left in the worktree for one module ('' = root project)."""
    return sorted((wt / (module or ".") / "build" / "test-results" / "test").glob("TEST-*.xml"))


def copy_reports(reports, dest):
    """Copy JUnit reports into a case folder without the machine name."""
    dest.mkdir(exist_ok=True)
    for report in reports:
        shutil.copy2(report, dest / report.name)
        hide_hostname(dest / report.name)


def add_full_run(cases_dir, short):
    """Run the whole suite on the worktree of a built case: results-full/ and the "full_run" part of metadata.json.

    `extra_failures` = failed tests that results/ does not have: the same cause seen by other tests, or flaky ones.
    """
    case = Path(cases_dir).resolve() / short
    wt = Path(cases_dir).resolve() / "_worktrees" / short
    if not wt.is_dir():
        sys.exit(f"[{short}] no worktree {wt}: move the case folder away and build the case again")
    meta_path = case / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    modules = list(meta["tests_run"])

    # Reports of an earlier run must not pass for new ones when the build breaks before the tests.
    for mod in modules:
        for old in module_reports(wt, mod):
            old.unlink()
    args = ["--continue", "-x", "jacocoTestReport"]
    for mod in modules:
        args += [gradle_project(mod) + "test", "--rerun"]
    print(f"[{short}] running the whole suite: {' '.join(args)}")
    run_gradle(wt, args, case / "gradle-full.log")

    reports = []
    for mod in modules:
        found = module_reports(wt, mod)
        if not found:
            sys.exit(f"[{short}] no reports for {gradle_project(mod)}test, see {case / 'gradle-full.log'}")
        reports += found
    res = case / "results-full"
    if res.is_dir():
        for old in res.glob("TEST-*.xml"):
            old.unlink()
    copy_reports(reports, res)

    totals, failures = parse_results(res)
    known = {(f["class"], f["test"]) for f in meta.get("failures", [])}
    extra = [f"{f['class']}#{f['test']}" for f in failures if (f["class"], f["test"]) not in known]
    meta["full_run"] = {"totals": totals, "failures": failures, "extra_failures": extra}
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[{short}] {totals} -> {len(failures)} failing tests, {len(extra)} not in results/")
    for test in extra:
        print(f"        extra: {test}")


def make_case(repo, cases_dir, sha, run, category="PRODUCT"):
    """Build cases/<sha>/ from one commit: prepare the worktree, run the commit's test classes, save.

    PRODUCT: old (buggy) main code + the commit's tests. TEST: the commit's main code + the old tests.
    """
    full = git(repo, "rev-parse", sha).strip()
    short = full[:9]
    subject = git(repo, "log", "-1", "--format=%s", full).strip()
    # First-parent diff works for plain and merge commits (merged PRs).
    files = [f for f in git(repo, "diff", "--name-only", full + "^1", full).splitlines() if f]
    main_files = [f for f in files if "/src/main/" in "/" + f]
    test_files = [f for f in files if "/src/test/" in "/" + f and f.endswith(".java")]
    if category == "TEST":  # only tests that existed before the commit can be outdated
        old = set(git(repo, "ls-tree", "-r", "--name-only", full + "^1").splitlines())
        test_files = [f for f in test_files if f in old]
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
    if category == "TEST":
        # Put the old tests back, keep the new main code. The change under test = the commit itself.
        git(wt, "checkout", full + "^1", "--", *test_files)
        diff = git(repo, "diff", full + "^1", full, "--", *main_files)
    else:
        # Put the buggy main code back, keep the fix's tests.
        git(wt, "checkout", full + "^1", "--", *main_files)
        # The change under test = fixed -> buggy (what a "bad PR" would look like).
        diff = git(repo, "diff", full, full + "^1", "--", *main_files)
    (case / "change.diff").write_text(diff, encoding="utf-8")

    by_module = {}
    for f in test_files:
        mod, rel = module_of(f)
        fqn = test_fqn(rel)
        if fqn:
            by_module.setdefault(mod, []).append(fqn)

    meta = {
        "case_id": short, "commit": full, "subject": subject,
        "expected_category": category,
        "buggy_files": main_files if category == "PRODUCT" else [], "tests_run": by_module,
    }
    if category == "TEST":
        meta["outdated_test_files"] = test_files
    if run:
        args = ["--continue", "-x", "jacocoTestReport"]
        for mod, classes in by_module.items():
            args.append(gradle_project(mod) + "test")
            for c in classes:
                args += ["--tests", c]
        print(f"[{short}] running: {' '.join(args)}")
        run_gradle(wt, args, case / "gradle.log")
        res = case / "results"
        for mod in by_module:
            copy_reports(module_reports(wt, mod), res)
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
    ap.add_argument("--category", choices=("PRODUCT", "TEST"), default="PRODUCT")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--no-run", action="store_true")
    mode.add_argument("--full", action="store_true", help="also run the whole suite into results-full/")
    a = ap.parse_args()
    for sha in a.commits:
        if not a.full:
            make_case(a.repo, a.cases, sha, run=not a.no_run, category=a.category)
            continue
        short = git(a.repo, "rev-parse", sha).strip()[:9]
        meta_path = Path(a.cases) / short / "metadata.json"
        if not meta_path.exists():
            make_case(a.repo, a.cases, sha, run=True, category=a.category)
        if meta_path.exists():  # make_case skips a commit without main and test changes
            add_full_run(a.cases, short)


if __name__ == "__main__":
    main()
