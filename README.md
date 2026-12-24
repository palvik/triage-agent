# triage-agent

**An LLM agent that triages a failed regression run.** It reads the JUnit reports and the code change of a
failed build, puts failures with one cause together, asks an LLM for the root cause and drafts one Jira bug per
cause, in the right project. A human approves every new bug.

The system under test is [WireMock](https://github.com/wiremock/wiremock) (5,000+ JUnit tests). The agent is
built with LangGraph and OpenAI structured output.

> Final project of the *Junior AI Engineer* course at Naya College (December 2026). Stage 1 of 3 works end to end;
> see [Status and roadmap](#status-and-roadmap).

## The problem

A red regression run often shows dozens of failed tests. Someone has to work out which failures share a cause,
whether the cause is the product, the test or the environment, and which change broke it. Then they have to file
bugs without filing the same bug five times. Automating this with an LLM brings its own risk: an agent that opens
a bug per failed test floods the tracker.

## How it works

```mermaid
flowchart TD
    A[JUnit XML<br/>+ git diff] --> B[load_run]
    subgraph G [LangGraph workflow]
        B --> C[group]
        C --> D[classify<br/><i>LLM, one call per group</i>]
        D --> V{validate<br/><i>cited facts exist?</i>}
        V -->|errors, 1 retry| D
        V -->|valid, or UNKNOWN| E[propose_bugs]
    end
    E --> F{bug-opening policy}
    F -->|open duplicate| H[comment on it<br/><i>automatic</i>]
    F -->|new bug| I[human Approve / Reject]
    I --> J[Jira: PROD / AUT / SYS]
    E --> K[Allure report<br/>with the verdicts]
```

1. **load_run** parses the JUnit XML reports (failed tests, stack traces, frames) and the unified diff (hunks with
   line ranges).
2. **group** puts failures with one cause together, in two passes, without the LLM:
   - *signature*: exception type + `class.method` of the first 3 WireMock frames (no line numbers, test and
     JUnit frames skipped); a trace without WireMock frames falls back to type + test class + normalised
     message;
   - *shared hunk*: groups whose frames land inside the same diff hunk are merged.
3. **classify** sends each group to the LLM: failed tests, messages, frames, the failing test's source and all
   diff hunks. The answer is a typed `FailureVerdict`: category (PRODUCT / TEST / SYSTEM / UNKNOWN), confidence,
   severity on the Jira Priority scale, show-stopper proposal, root cause, suspected hunk and evidence.
4. **validate** checks in plain code that every cited test, frame, hunk and quote exists in the input, and that
   PRODUCT names a hunk. A bad verdict goes back to the LLM once with the list of errors; if it is still bad, it
   becomes UNKNOWN and gets no bug.
5. **propose_bugs** turns verdicts into bug drafts in Jira wiki markup: root cause, failed tests, a Gradle
   command to reproduce with expected vs. actual, the suspected change and a shortened stack trace.
   *One bug per suspected change*: groups that cite the same hunk become one bug.
6. **Bug-opening policy** (outside the graph for now): an open issue with the group's label is a duplicate and
   gets a comment; a new bug waits for a human; a proposed show stopper is always asked, and only a human makes
   it Priority Highest. UNKNOWN gets no ticket.

### Example: case `8939df930` (gzip-mislabelled body)

Reverting a real WireMock fix makes 3 of 19 tests fail: `ZipException`, `EOFException` and an HTTP acceptance
test that gets `500` instead of the body. The signatures give 3 groups; two of them share a frame inside the same
hunk of `StreamSources.java`, so the hunk merge leaves 2. The HTTP test's stack trace never reaches WireMock code,
but the model reads `ZipException: Not in GZIP format` in the response and names the same hunk. Both verdicts:
PRODUCT, confidence above 0.95. Result: **one bug** in project PROD, listing all 3 tests.

## Design decisions

- **Cheap evidence in the prompt, not behind tools.** Stack trace, diff hunks and test source always go into the
  prompt. Tools (stage 3) are for expensive evidence the agent should pay for only when unsure: rerunning tests
  takes minutes of Gradle, per-test coverage a JaCoCo run.
- **LLM confidence is never trusted alone.** Grouping and the hunk merge are plain code; the LLM proposes,
  objective signals and a human decide.
- **Against a bug avalanche:** grouping, one bug per suspected change, duplicate search by label (comment instead
  of a new issue), and `approval_mode: none | new_bugs | all` (default `new_bugs`: every new bug needs Approve).
  The evaluation counts unnecessary approvals, the argument for automating confident cases later.
- **A fenced Jira client.** Every JQL the agent runs is scoped to `project in (PROD, AUT, SYS)`. The answer key
  lives in a separate Jira project the agent can never read. Every issue and comment it writes carries the label
  `triage-agent`, so its output is one query away and the cleanup script touches nothing else.
- **Golden cases from real commits.** `tools/make_product_case.py` works in a git worktree and stores the reports, the
  diff and the known answer. PRODUCT: the buggy main code from before a real fix + the fix's new tests. TEST: the new
  main code of a commit that changed behaviour on purpose + the old tests it had to update.
  `--full` also runs the whole suite (5,000+ tests, about 2 minutes) into `results-full/`; `run`, `evaluate` and `cli`
  read it with `--results results-full`.

## Evaluation

`python -m triage.evaluate` runs the graph on every golden case and scores it against `cases/<id>/metadata.json`.

| case | expected | real cause | failed tests | groups | bugs drafted |
|---|---|---|---|---|---|
| `ca32b117f` | PRODUCT | dribble stream not closed | 1 | 1 | 1 |
| `8939df930` | PRODUCT | gzip-mislabelled body | 3 | 2 | 1 |
| `fec249424` | PRODUCT | null transformer parameter | 3 | 3 | 2 |
| `268453e46` | TEST | tests expect the old `arrayRemove` error text | 2 | 1 | 1 |
| `4e33f32d5` | TEST | test expects the old `toJson` result for null | 1 | 1 | 1 |

gpt-6-luna, 23.12.2026: **8/8** groups classified right, **6 bugs for 5 real causes**, no false show stoppers.

Two models on the three PRODUCT cases, same prompt, 3 runs each, 23.12.2026:

| | gpt-4.1-mini (temperature 0) | gpt-6-luna (current) |
|---|---|---|
| groups classified right | 6/6 | 6/6 |
| suspected hunk in the file the real fix changed | 6/6 | 6/6 |
| bugs for 3 real causes | 4 | 4 |
| false show-stopper proposals per run | 2, 1, 2 | 0, 0, 0 |

OpenAI retires gpt-4.1-mini on 14.01.2027; gpt-6-luna is the replacement it recommends. Merging by suspected change
brought the bugs down from 6 to 4. A human still decides on every show stopper.

Known limits: in `fec249424` the same mistake sits in two files, i.e. two hunks, so it still gives two bugs
(needs an LLM "same root cause" merge). Five cases are a first signal, not proof: both TEST cases are easy (the
diff shows the changed value the test asserts), and SYSTEM and UNKNOWN have no case yet.

## Status and roadmap

- [x] JUnit XML and diff parsing, two-pass grouping
- [x] LangGraph workflow, structured-output classification with the test source in the prompt
- [x] Bug drafts with reproduce steps; Jira create / duplicate search / comment; cleanup script
- [x] Evaluation harness on golden cases; Allure report with the verdicts
- [x] Playground: fixed vs. buggy WireMock builds of each golden case
- [x] `validate` node: every cited test, frame, hunk and quote must exist; one retry, then UNKNOWN
- [ ] Human approval as a LangGraph `interrupt` + FastAPI endpoint, state in a SQLite checkpointer
- [x] TEST golden cases from commits that changed behaviour on purpose
- [ ] SYSTEM golden cases (busy port, low `-Xmx`, other time zone, no network), more and harder TEST cases
- [ ] A second model that checks whether the verdict follows from the evidence (needs harder golden cases first)
- [ ] Agent with tools (`rerun_tests`, `coverage_vs_diff`, `search_past_failures`, ...) vs. without, and long-term
      memory (LangGraph `Store`: flaky-test history, past verdicts as few-shot examples)
- [ ] Email summary per run; circuit breaker for mass failures

## Tech stack

Python 3.12+, LangGraph, LangChain OpenAI (gpt-6-luna, structured output), Pydantic, httpx (Jira Cloud REST API),
pytest (153 tests, no network: fake LLM and fake Jira transport), Allure 2, WireMock + Gradle + JaCoCo on the Java
side.

## Project layout

```
triage/            the agent
  junit.py           JUnit XML -> failed tests          stacktrace.py   frames, shortened traces
  diff.py            unified diff -> hunks              grouping.py     signature + hunk merge
  graph.py           LangGraph workflow                 classify.py     prompt + LLM call
  verdict.py         FailureVerdict (structured output) source.py       failing test's source
  validate.py        do the cited facts exist?
  bugs.py            bug drafts, one per cause          jira.py         fenced Jira client
  run.py             CLI: one case                      evaluate.py     CLI: all golden cases
  allure.py          Allure results                     cli.py          CLI: show the grouping
cases/<sha>/       golden cases: change.diff, metadata.json, results/*.xml (+ results-full/ = the whole suite)
tools/             make_product_case.py (golden cases), jira_cleanup.py, exec_reader.py (JaCoCo)
playground/        fixed vs. buggy WireMock jars and repro scripts
tests/             pytest
eval/runs/         evaluation results (JSON)
docs/              project brief, course map, the deck, demo script and speech (Russian)
```

## Getting started

### Environment
Python 3.12+. On Windows, run the agent in WSL2: Smart App Control can block the unsigned `meteorjson` DLL that
`langgraph-sdk` needs.

```bash
python3 -m venv ~/venvs/triage-agent
~/venvs/triage-agent/bin/pip install -r <(grep -v '^colorama==' requirements.lock | tr -d '\r')
source ~/venvs/triage-agent/bin/activate
python -m pytest -p no:cacheprovider        # no network, no keys needed
python -m triage.cli cases/8939df930         # the grouping of one case, no LLM
```

Copy `.env.example` to `.env` and fill in `OPENAI_API_KEY` (and the Jira settings for `--jira`).

### Run

```bash
python -m triage.run cases/8939df930                     # dry run: groups, verdicts, bug drafts
python -m triage.run cases/8939df930 --jira              # act in Jira: comment on duplicates, ask before new bugs
python -m triage.run cases/8939df930 --allure            # also write Allure results to out/allure-results/<id>
python -m triage.evaluate                                # score all golden cases -> eval/runs/<time>.json
```

### Allure report
Allure 2 CLI needs Java 17+. After a run with `--allure`:

```bash
allure generate --single-file out/allure-results/<id> -o out/allure-report/<id> --clean
```

`index.html` opens without a server. Categories tab = the agent's categories; Behaviors tab = category -> bug ->
tests. Each failed test shows the agent's analysis (verdict, bug, expected/actual, how to reproduce, suspected
change, evidence) and the attachments "Triage analysis", "Bug draft (<project>)" (exactly what goes to Jira) and
"Suspected change"; with `--jira`, also the link to the issue. Allure strips styles from descriptions, hence the
plain "■ HEADING" layout there.

### Playground
`playground/` builds a fixed and a buggy WireMock jar for each golden case and shows the bug from the outside,
e.g. the same request gives `200` on the fixed build and `500 ZipException` on the buggy one. See
[playground/README.md](playground/README.md).

### Cleaning Jira
`tools/jira_cleanup.py` works only on issues labelled `triage-agent` in PROD/AUT/SYS; the client also refuses an
issue without the label.

```bash
python tools/jira_cleanup.py                                   # list, change nothing
python tools/jira_cleanup.py --close                           # comment + move the open ones to Done
python tools/jira_cleanup.py --delete                          # delete for good, after you type "delete"
python tools/jira_cleanup.py --close --label triage-group-<id> # one failure group only
```

A closed issue no longer counts as a duplicate, so the next run opens a fresh bug for that group.

## License

[MIT](LICENSE). The golden cases contain material from WireMock under the Apache License 2.0.

## Acknowledgements

[WireMock](https://github.com/wiremock/wiremock) (Apache License 2.0) is the system under test; the golden cases
contain diffs and test reports from its history. Built as the final project of the Naya College
*Junior AI Engineer* course.
