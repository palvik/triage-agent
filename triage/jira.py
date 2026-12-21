"""Minimal Jira Cloud REST client: create a bug, find an open duplicate, comment; close or delete the agent's issues.

Safety rules (CLAUDE.md):
- the agent may touch only the projects PROD, AUT, SYS (or what JIRA_PROJECT_* name); every JQL is
  scoped to them, so the answer key in GOLD is never read;
- every issue the agent creates carries the label `triage-agent`; every comment starts with [triage-agent];
- closing and deleting work only on issues that carry `triage-agent` (checked on the issue itself);
- the API token comes from the environment and is never printed (repr hides it).
"""
import os
import re

import httpx

from triage.bugs import AGENT_LABEL, BugDraft

_ISSUE_KEY_RE = re.compile(r"^([A-Z][A-Z0-9_]+)-\d+$")
_SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class JiraError(RuntimeError):
    """A refused call (guard) or an HTTP error from Jira."""


def allowed_projects() -> tuple[str, ...]:
    """The projects the agent may touch: JIRA_PROJECT_PRODUCT/TEST/SYSTEM, default PROD, AUT, SYS."""
    return tuple(
        os.getenv(f"JIRA_PROJECT_{c}", d) for c, d in (("PRODUCT", "PROD"), ("TEST", "AUT"), ("SYSTEM", "SYS"))
    )


class JiraClient:
    """Jira Cloud REST client limited to the allowed projects (see the module docstring)."""
    def __init__(self, base_url: str, email: str, token: str, projects: tuple[str, ...] | None = None,
                 transport: httpx.BaseTransport | None = None):
        """transport: a fake httpx transport for tests; None = real HTTP."""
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
        """Client from JIRA_BASE_URL, JIRA_EMAIL and JIRA_API_TOKEN (loaded from .env)."""
        missing = [k for k in ("JIRA_BASE_URL", "JIRA_EMAIL", "JIRA_API_TOKEN") if not os.getenv(k)]
        if missing:
            raise JiraError(f"missing in .env: {', '.join(missing)}")
        return cls(os.environ["JIRA_BASE_URL"], os.environ["JIRA_EMAIL"], os.environ["JIRA_API_TOKEN"])

    def __repr__(self) -> str:
        """Without the token."""
        return f"JiraClient({self.base_url!r}, projects={self.projects})"

    def close(self) -> None:
        """Close the HTTP connection."""
        self._http.close()

    # --- guards -------------------------------------------------------------------------------

    def _check_project(self, project: str) -> None:
        """Raise JiraError unless the project is allowed."""
        if project not in self.projects:
            raise JiraError(f"project {project!r} is not allowed (allowed: {', '.join(self.projects)})")

    def _check_issue_key(self, key: str) -> None:
        """Raise JiraError unless the key looks like PROJ-123 and PROJ is allowed."""
        m = _ISSUE_KEY_RE.match(key)
        if not m:
            raise JiraError(f"not an issue key: {key!r}")
        self._check_project(m.group(1))

    def scoped_jql(self, condition: str) -> str:
        """`project in (<allowed>) AND (<condition>)`: the only way JQL leaves this client."""
        return f"project in ({', '.join(self.projects)}) AND ({condition})"

    # --- calls --------------------------------------------------------------------------------

    def _request(self, method: str, path: str, **kwargs) -> dict:
        """One HTTP call; JiraError on status >= 400; the JSON answer ({} when empty)."""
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
        """Link to the issue in the Jira web UI."""
        return f"{self.base_url}/browse/{key}"

    # --- cleanup (tools/jira_cleanup.py) ------------------------------------------------------

    def _check_agent_issue(self, key: str) -> None:
        """Refuse unless the issue is in an allowed project AND carries the agent's label."""
        self._check_issue_key(key)
        labels = self._request("GET", f"/rest/api/2/issue/{key}", params={"fields": "labels"})["fields"]["labels"]
        if AGENT_LABEL not in labels:
            raise JiraError(f"{key} has no label {AGENT_LABEL!r}: not the agent's issue, left alone")

    def close_issue(self, key: str, comment: str | None = None) -> str:
        """Move one of the agent's issues to a Done status (optional comment first); returns the status name."""
        self._check_agent_issue(key)
        transitions = self._request("GET", f"/rest/api/2/issue/{key}/transitions")["transitions"]
        done = next((t for t in transitions if t["to"]["statusCategory"]["key"] == "done"), None)
        if done is None:
            raise JiraError(f"{key}: no transition to a Done status ({[t['name'] for t in transitions]})")
        if comment:
            self.add_comment(key, comment)
        self._request("POST", f"/rest/api/2/issue/{key}/transitions", json={"transition": {"id": done["id"]}})
        return done["to"]["name"]

    def delete_issue(self, key: str) -> None:
        """Delete one of the agent's issues for good (no undo in Jira)."""
        self._check_agent_issue(key)
        self._request("DELETE", f"/rest/api/2/issue/{key}")
