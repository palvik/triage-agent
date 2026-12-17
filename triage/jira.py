"""Minimal Jira Cloud REST client: create a bug, find an open duplicate, comment.

Safety rules (CLAUDE.md):
- the agent may touch only the projects PROD, AUT, SYS (or what JIRA_PROJECT_* name); every JQL is
  scoped to them, so the answer key in GOLD is never read;
- every issue the agent creates carries the label `triage-agent`; every comment starts with [triage-agent];
- the API token comes from the environment and is never printed (repr hides it).
"""
import os
import re

import httpx

from triage.bugs import AGENT_LABEL, BugDraft

_ISSUE_KEY_RE = re.compile(r"^([A-Z][A-Z0-9_]+)-\d+$")
_SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class JiraError(RuntimeError):
    pass


def allowed_projects() -> tuple[str, ...]:
    return tuple(
        os.getenv(f"JIRA_PROJECT_{c}", d) for c, d in (("PRODUCT", "PROD"), ("TEST", "AUT"), ("SYSTEM", "SYS"))
    )


class JiraClient:
    def __init__(self, base_url: str, email: str, token: str, projects: tuple[str, ...] | None = None,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.projects = projects or allowed_projects()
        self._http = httpx.Client(
            base_url=self.base_url,
            auth=(email, token),
            headers={"Accept": "application/json"},
            timeout=30,
            transport=transport,
        )

    @classmethod
    def from_env(cls) -> "JiraClient":
        missing = [k for k in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN") if not os.getenv(k)]
        if missing:
            raise JiraError(f"missing in .env: {', '.join(missing)}")
        return cls(os.environ["JIRA_BASE_URL"], os.environ["JIRA_EMAIL"], os.environ["JIRA_API_TOKEN"])

    def __repr__(self) -> str:
        return f"JiraClient({self.base_url!r}, projects={self.projects})"

    def close(self) -> None:
        self._http.close()

    # --- guards -------------------------------------------------------------------------------

    def _check_project(self, project: str) -> None:
        if project not in self.projects:
            raise JiraError(f"project {project!r} is not allowed (allowed: {', '.join(self.projects)})")

    def _check_issue_key(self, key: str) -> None:
        m = _ISSUE_KEY_RE.match(key)
        if not m:
            raise JiraError(f"not an issue key: {key!r}")
        self._check_project(m.group(1))

    def scoped_jql(self, condition: str) -> str:
        """`project in (<allowed>) AND (<condition>)`: the only way JQL leaves this client."""
        return f"project in ({', '.join(self.projects)}) AND ({condition})"

    # --- calls --------------------------------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs) -> dict:
        r = self._http.request(method, path, **kwargs)
        if r.status_code >= 400:
            raise JiraError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else {}

    def search(self, condition: str, fields: list[str] | None = None, max_results: int = 20) -> list[dict]:
        """Issues matching `condition`, always inside the allowed projects."""
        body = {
            "jql": self.scoped_jql(condition) + " ORDER BY created DESC",
            "fields": fields or ["summary", "status", "labels", "priority"],
            "maxResults": max_results,
        }
        return self._request("POST", "/rest/api/3/search/jql", json=body).get("issues", [])

    def find_open_by_label(self, label: str) -> str | None:
        """Key of the newest not-done issue with this label, or None."""
        if not _SAFE_LABEL_RE.match(label):
            raise JiraError(f"unsafe label: {label!r}")
        issues = self.search(f'labels = "{label}" AND statusCategory != Done', fields=["summary"], max_results=1)
        return issues[0]["key"] if issues else None

    def create_issue(self, draft: BugDraft, priority: str | None = None, extra_labels: list[str] = ()) -> str:
        """Create a Bug from a draft; returns the issue key."""
        self._check_project(draft.project)
        labels = list(dict.fromkeys([AGENT_LABEL, *draft.labels, *extra_labels]))
        fields = {
            "project": {"key": draft.project},
            "issuetype": {"name": "Bug"},
            "summary": draft.summary,
            "description": draft.description,
            "priority": {"name": priority or draft.priority},
            "labels": labels,
        }
        return self._request("POST", "/rest/api/2/issue", json={"fields": fields})["key"]

    def add_comment(self, key: str, text: str) -> str:
        """Comment on an issue of an allowed project; returns the comment id."""
        self._check_issue_key(key)
        body = text if text.startswith(f"[{AGENT_LABEL}]") else f"[{AGENT_LABEL}] {text}"
        return self._request("POST", f"/rest/api/2/issue/{key}/comment", json={"body": body})["id"]

    def browse_url(self, key: str) -> str:
        return f"{self.base_url}/browse/{key}"
