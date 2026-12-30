#!/usr/bin/env python3
"""Create one Hermes Kanban task for each eligible allowlisted GitHub issue.

Hermes Helmet's control loop is designed to run inside the containerized Hermes
runtime (typically via a no-agent cron job). It uses the runtime ``gh`` binary
for GitHub API access and the ``hermes`` CLI for Kanban operations. The poller
never reads, logs, or persists token values itself.
"""


from __future__ import annotations

from hermes_helmet.worker_roles import for_issue, for_role

import argparse
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from typing import Protocol, Sequence
from urllib.parse import urlencode

from hermes_helmet.authority import (
    AuthorityError,
    Policy,
    Repository,
    ResolvedRoute,
    is_trusted_bot,
    is_trusted_human,
    load_policy as load_authority_policy,
    render_issue_task_body,
    render_repair_task_body,
    render_review_task_body,
    routed_branch,
    verify_worker_identity,
)


DEFAULT_CONFIG = Path("/opt/data/github-issue-poller/policy.json")
DEFAULT_LEDGER = Path("/opt/data/github-issue-poller/ledger.sqlite3")
DEFAULT_GH = "/usr/local/bin/gh"
DEFAULT_HERMES = "/opt/hermes/.venv/bin/hermes"
# Overridable for tests and alternate layouts.
GH = DEFAULT_GH
HERMES = DEFAULT_HERMES
CREATED_BY = "github-issue-poller"
REPOSITORY_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ISSUE_URL_RE = re.compile(
    r"^https://github\.com/(?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/(?P<number>\d+)$"
)
PULL_REQUEST_URL_RE = re.compile(
    r"https://github\.com/(?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(?P<number>\d+)"
)
TRUSTED_REVIEW_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
REVIEW_EVENT_KINDS = frozenset({"reviewed", "commented"})
TERMINAL_TASK_STATUSES = frozenset({"done", "archived"})
GITHUB_TIMELINE_ACCEPT = "Accept: application/vnd.github+json"


class PollerError(RuntimeError):
    """The poller cannot safely complete one pass."""


@dataclass(frozen=True)
class Issue:
    repository: Repository
    number: int
    title: str
    body: str
    # Operator-configured route resolved from the tracking issue's labels. The
    # issue (``repository``/``number``) stays the delivery and acceptance
    # identity; the checkout, branch, PR repository and completion contract
    # follow ``workspace_repository``.
    route: ResolvedRoute | None = None

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repository.slug}/issues/{self.number}"

    @property
    def workspace_repository(self) -> Repository:
        return self.route.implementation if self.route is not None else self.repository

    @property
    def branch(self) -> str:
        if self.route is not None:
            return routed_branch(self.url)
        name = self.repository.slug.rsplit("/", 1)[1].lower()
        return f"automation/{name}-{self.number}"


@dataclass(frozen=True)
class PullRequestContext:
    repository: Repository
    issue_number: int
    pull_number: int
    pull_url: str
    root_task_id: str
    assignee: str
    workspace_path: Path
    branch_name: str
    # Tracking repository slug when the pull request lives elsewhere; empty
    # for the default same-repository flow.
    tracking_slug: str = ""

    @property
    def routed(self) -> bool:
        return bool(self.tracking_slug)


@dataclass(frozen=True)
class ReviewEvent:
    event_id: int
    kind: str
    state: str
    actor: str
    url: str
    timestamp: str

    @property
    def sort_key(self) -> tuple[str, str, int]:
        return (self.timestamp, self.kind, self.event_id)

    def idempotency_key(self, context: PullRequestContext) -> str:
        return (
            f"github-pr-event:{context.repository.slug}:{context.pull_number}:"
            f"{self.kind}:{self.event_id}"
        )


@dataclass
class PollResult:
    created: list[tuple[Issue, str]]
    warnings: list[str]
    errors: list[str]
    review_tasks: list[tuple[ReviewRequest, str]] = field(default_factory=list)


@dataclass(frozen=True)
class PullRequestWatch:
    pull_url: str | None
    discovery_complete: bool
    cursor: tuple[str, str, int] | None
    last_repair_task_id: str | None


class Runner(Protocol):
    def run(self, command: Sequence[str]) -> str: ...


_BATCH_TASK_READ_PROGRAM = r"""
import argparse, contextlib, io, json, sys
from hermes_cli.kanban import build_parser, kanban_command
parser = argparse.ArgumentParser()
build_parser(parser.add_subparsers(dest='command'))
results = {}
for task_id in json.loads(sys.argv[2]):
    output, errors = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            args = parser.parse_args(['kanban', '--board', sys.argv[1], 'show', task_id, '--json'])
            code = kanban_command(args)
        results[task_id] = {'output': output.getvalue()} if code == 0 else {'error': True}
    except (Exception, SystemExit):
        results[task_id] = {'error': True}
print(json.dumps(results))
"""


class SubprocessRunner:
    def read_tasks(self, board: str, task_ids: Sequence[str]) -> dict[str, dict] | None:
        """Amortize native CLI initialization; no writes or cross-cycle cache.

        Alternate runtimes without the native dispatcher keep the ordinary
        bounded CLI path. Per-task failures remain failures, never empty tasks.
        """
        python = Path(HERMES).parent / 'python'
        if not python.is_file():
            return None
        try:
            output = self.run([str(python), '-c', _BATCH_TASK_READ_PROGRAM,
                               board, json.dumps(list(task_ids))])
            results = json.loads(output)
        except (PollerError, ValueError):
            return None
        if not isinstance(results, dict) or set(results) != set(task_ids):
            return None
        if not all(isinstance(v, dict) and (isinstance(v.get('output'), str)
                   or v.get('error') is True) for v in results.values()):
            return None
        return results

    def run(self, command: Sequence[str]) -> str:
        completed = subprocess.run(
            list(command), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        if completed.returncode:
            executable = Path(command[0]).name
            raise PollerError(
                f"command failed ({executable}, exit {completed.returncode}); "
                "subprocess output withheld"
            )
        return completed.stdout


def load_policy(path: Path) -> Policy:
    """Load the adopter authority/policy document used by the control loop."""

    try:
        return load_authority_policy(path)
    except AuthorityError as exc:
        raise PollerError(str(exc)) from exc


def _github_api(
    runner: Runner,
    endpoint: str,
    *,
    headers: Sequence[str] = (),
) -> list[object]:
    command = [GH, "api", "--paginate"]
    for header in headers:
        command.extend(["-H", header])
    command.append(endpoint)
    output = runner.run(command)
    decoder = json.JSONDecoder()
    records: list[object] = []
    index = 0
    while index < len(output):
        while index < len(output) and output[index].isspace():
            index += 1
        if index == len(output):
            break
        try:
            page, index = decoder.raw_decode(output, index)
        except json.JSONDecodeError as exc:
            raise PollerError("GitHub API returned invalid JSON") from exc
        if not isinstance(page, list):
            raise PollerError("GitHub API returned a non-list page")
        records.extend(page)
    return records


def verify_identity(policy: Policy, runner: Runner) -> None:
    """Require the live GitHub login to be the configured worker identity."""

    identity = runner.run([GH, "api", "user", "--jq", ".login"]).strip()
    try:
        verify_worker_identity(policy, identity)
    except AuthorityError as exc:
        raise PollerError(str(exc)) from exc


def _label_names(raw: object) -> set[str]:
    if not isinstance(raw, list):
        return set()
    return {
        item["name"]
        for item in raw
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }


def list_eligible_issues(
    policy: Policy, runner: Runner
) -> tuple[list[Issue], list[str], list[str]]:
    issues: list[Issue] = []
    warnings: list[str] = []
    errors: list[str] = []
    for repository in policy.repositories:
        query = urlencode(
            {"state": "open", "labels": policy.required_label, "per_page": "100"}
        )
        try:
            records = _github_api(runner, f"repos/{repository.slug}/issues?{query}")
        except PollerError as exc:
            errors.append(f"Failed to list {repository.slug}: {exc}")
            continue
        for raw in records:
            if not isinstance(raw, dict):
                warnings.append(f"Skipped malformed issue record from {repository.slug}.")
                continue
            if "pull_request" in raw or raw.get("state") != "open":
                continue
            if policy.required_label not in _label_names(raw.get("labels")):
                continue
            number = raw.get("number")
            title = raw.get("title")
            body = raw.get("body")
            if not isinstance(number, int) or number < 1 or not isinstance(title, str) or not title.strip():
                warnings.append(f"Skipped malformed eligible issue from {repository.slug}.")
                continue
            if body is not None and not isinstance(body, str):
                warnings.append(f"Skipped malformed eligible issue from {repository.slug}.")
                continue
            try:
                route = policy.route_for_labels(
                    repository.slug, sorted(_label_names(raw.get("labels")))
                )
            except AuthorityError as exc:
                errors.append(f"Skipped {repository.slug}#{number}: route {exc}")
                continue
            issues.append(Issue(repository, number, title.strip(), body or "", route))
    return issues, warnings, errors


def _task_body(issue: Issue, policy: Policy) -> str:
    return render_issue_task_body(
        issue_url=issue.url,
        issue_body=issue.body,
        policy=policy,
        route=issue.route,
        branch=issue.branch if issue.route is not None else None,
    )


def _ensure_ledger(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS issue_tasks (
            issue_url TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS pull_request_watches (
            issue_url TEXT PRIMARY KEY,
            pull_url TEXT,
            discovery_complete INTEGER NOT NULL DEFAULT 0,
            last_event_at TEXT,
            last_event_kind TEXT,
            last_event_id INTEGER,
            last_repair_task_id TEXT
        )
        """
    )
    # Retired tracking-issue URLs (explicit transfer adoption). Additive: it
    # lets a retained old URL resolve to the one existing root instead of
    # creating a second one.
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS issue_aliases (
            retired_url TEXT PRIMARY KEY,
            current_url TEXT NOT NULL,
            adopted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def _current_issue_url(connection: sqlite3.Connection, issue_url: str) -> str:
    row = connection.execute(
        "SELECT current_url FROM issue_aliases WHERE retired_url = ?", (issue_url,)
    ).fetchone()
    return str(row[0]) if row else issue_url


def current_issue_url(ledger: Path, issue_url: str) -> str:
    """Read-only: the current tracking URL for a possibly retired one.

    Tolerates a missing ledger or a ledger written before aliases existed.
    """

    if not ledger.is_file():
        return issue_url
    connection = sqlite3.connect(ledger, timeout=30)
    try:
        return _current_issue_url(connection, issue_url)
    except sqlite3.OperationalError:
        return issue_url
    finally:
        connection.close()


def rekey_issue_ledger(
    ledger: Path, *, old_url: str, new_url: str, task_id: str
) -> bool:
    """Atomically move one tracked issue's ledger identity to its new URL.

    The root task, creation order and pull-request watch (cursor and repair
    chain) are preserved by re-keying the existing rows, never by copying or
    resetting them. Returns ``False`` when the adoption already happened.
    Raises ``PollerError`` for a missing root, a different root, or a
    conflicting root/watch at the new URL.
    """

    connection = sqlite3.connect(ledger, timeout=30, isolation_level=None)
    try:
        _ensure_ledger(connection)
        connection.execute("BEGIN IMMEDIATE")
        old_row = connection.execute(
            "SELECT task_id FROM issue_tasks WHERE issue_url = ?", (old_url,)
        ).fetchone()
        new_row = connection.execute(
            "SELECT task_id FROM issue_tasks WHERE issue_url = ?", (new_url,)
        ).fetchone()
        alias = connection.execute(
            "SELECT current_url FROM issue_aliases WHERE retired_url = ?", (old_url,)
        ).fetchone()
        if old_row is None:
            if (
                new_row is not None
                and str(new_row[0]) == task_id
                and alias is not None
                and str(alias[0]) == new_url
            ):
                connection.execute("COMMIT")
                return False
            raise PollerError("ledger has no root for the retired tracking URL")
        if str(old_row[0]) != task_id:
            raise PollerError("ledger root differs from the validated root task")
        if new_row is not None:
            raise PollerError("ledger already has a root for the new tracking URL")
        if connection.execute(
            "SELECT 1 FROM issue_aliases WHERE retired_url = ?", (new_url,)
        ).fetchone():
            raise PollerError("new tracking URL is a retired alias of another issue")
        if connection.execute(
            "SELECT 1 FROM pull_request_watches WHERE issue_url = ?", (new_url,)
        ).fetchone():
            raise PollerError("ledger already has a pull-request watch for the new URL")
        connection.execute(
            "UPDATE issue_tasks SET issue_url = ? WHERE issue_url = ?", (new_url, old_url)
        )
        connection.execute(
            "UPDATE pull_request_watches SET issue_url = ? WHERE issue_url = ?",
            (new_url, old_url),
        )
        connection.execute(
            "UPDATE issue_aliases SET current_url = ? WHERE current_url = ?",
            (new_url, old_url),
        )
        connection.execute(
            "INSERT OR REPLACE INTO issue_aliases(retired_url, current_url) VALUES (?, ?)",
            (old_url, new_url),
        )
        connection.execute("COMMIT")
        return True
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def _watch_state(
    connection: sqlite3.Connection,
    issue_url: str,
) -> PullRequestWatch:
    row = connection.execute(
        """
        SELECT pull_url, discovery_complete, last_event_at, last_event_kind,
               last_event_id, last_repair_task_id
        FROM pull_request_watches
        WHERE issue_url = ?
        """,
        (issue_url,),
    ).fetchone()
    if row is None:
        return PullRequestWatch(None, False, None, None)
    cursor = None
    if row[2] is not None and row[3] is not None and row[4] is not None:
        cursor = (str(row[2]), str(row[3]), int(row[4]))
    return PullRequestWatch(
        pull_url=str(row[0]) if row[0] is not None else None,
        discovery_complete=bool(row[1]),
        cursor=cursor,
        last_repair_task_id=str(row[5]) if row[5] is not None else None,
    )


def _save_watch_discovery(
    connection: sqlite3.Connection,
    issue_url: str,
    *,
    pull_url: str | None,
    complete: bool,
) -> None:
    connection.execute(
        """
        INSERT INTO pull_request_watches(issue_url, pull_url, discovery_complete)
        VALUES (?, ?, ?)
        ON CONFLICT(issue_url) DO UPDATE SET
            pull_url = excluded.pull_url,
            discovery_complete = excluded.discovery_complete
        """,
        (issue_url, pull_url, int(complete)),
    )


def _save_review_progress(
    connection: sqlite3.Connection,
    issue_url: str,
    event: ReviewEvent,
    task_id: str,
) -> None:
    connection.execute(
        """
        INSERT INTO pull_request_watches(
            issue_url, discovery_complete, last_event_at, last_event_kind,
            last_event_id, last_repair_task_id
        )
        VALUES (?, 1, ?, ?, ?, ?)
        ON CONFLICT(issue_url) DO UPDATE SET
            last_event_at = excluded.last_event_at,
            last_event_kind = excluded.last_event_kind,
            last_event_id = excluded.last_event_id,
            last_repair_task_id = excluded.last_repair_task_id
        """,
        (issue_url, event.timestamp, event.kind, event.event_id, task_id),
    )


def _tracked_tasks(ledger: Path) -> list[tuple[str, str]]:
    ledger.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(ledger, timeout=30)
    try:
        _ensure_ledger(connection)
        return [
            (str(row[0]), str(row[1]))
            for row in connection.execute(
                "SELECT issue_url, task_id FROM issue_tasks ORDER BY created_at, issue_url"
            ).fetchall()
        ]
    finally:
        connection.close()


def _kanban_max_runtime_args(policy: Policy) -> list[str]:
    seconds = policy.budgets.worker_max_runtime_seconds
    if type(seconds) is not int or seconds < 1:
        raise PollerError("policy budgets.worker_max_runtime_seconds must be a positive integer")
    return ["--max-runtime", str(seconds)]


def _kanban_task(policy: Policy, task_id: str, runner: Runner) -> dict[str, object]:
    output = runner.run(
        [
            HERMES,
            "kanban",
            "--board",
            policy.board,
            "show",
            task_id,
            "--json",
        ]
    )
    try:
        payload = json.loads(output)
    except json.JSONDecodeError as exc:
        raise PollerError(f"Kanban show returned invalid JSON for {task_id}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("task"), dict):
        raise PollerError(f"Kanban show returned invalid task data for {task_id}")
    return payload


PULL_REQUEST_METADATA_KEYS = ("pr_url", "published_pr")


def _pull_request_url(payload: dict[str, object], *, task_id: str) -> str | None:
    runs = payload.get("runs")
    if not isinstance(runs, list):
        return None
    for run in reversed(runs):
        if not isinstance(run, dict) or not isinstance(run.get("metadata"), dict):
            continue
        found: list[str] = []
        for key in PULL_REQUEST_METADATA_KEYS:
            value = run["metadata"].get(key)
            if not isinstance(value, str):
                continue
            stripped = value.strip()
            if not PULL_REQUEST_URL_RE.fullmatch(stripped):
                continue
            if stripped not in found:
                found.append(stripped)
        if len(found) > 1:
            raise PollerError(f"task {task_id} has disagreeing pull request metadata")
        if found:
            return found[0]
    return None


def _pull_request_context(
    issue_url: str,
    task_id: str,
    policy: Policy,
    runner: Runner,
) -> PullRequestContext | None:
    return _pull_request_context_from_payload(
        issue_url,
        task_id,
        policy,
        _kanban_task(policy, task_id, runner),
    )


def _pull_request_context_from_payload(
    issue_url: str,
    task_id: str,
    policy: Policy,
    payload: dict[str, object],
) -> PullRequestContext | None:
    issue_match = ISSUE_URL_RE.fullmatch(issue_url)
    if issue_match is None:
        raise PollerError(f"ledger contains an invalid issue URL: {issue_url}")
    tracking = next(
        (
            candidate
            for candidate in policy.repositories
            if candidate.slug == issue_match.group("slug")
        ),
        None,
    )
    if tracking is None:
        return None

    pull_url = _pull_request_url(payload, task_id=task_id)
    if pull_url is None:
        return None
    pull_match = PULL_REQUEST_URL_RE.fullmatch(pull_url)
    if pull_match is None:
        raise PollerError(f"task {task_id} references a pull request outside {tracking.slug}")
    repository = tracking
    tracking_slug = ""
    if pull_match.group("slug") != tracking.slug:
        # A foreign pull request is valid only for an explicitly configured
        # route target, and only for a task dispatched into that checkout.
        route = policy.route_for_target(tracking.slug, pull_match.group("slug"))
        if route is None:
            raise PollerError(
                f"task {task_id} references a pull request outside {tracking.slug}"
            )
        repository = route.implementation
        tracking_slug = tracking.slug

    task = payload["task"]
    assert isinstance(task, dict)
    workspace_kind = task.get("workspace_kind")
    workspace_path = task.get("workspace_path")
    branch_name = task.get("branch_name")
    if workspace_kind != "worktree":
        raise PollerError(f"task {task_id} pull request is not backed by a worktree")
    if not isinstance(workspace_path, str) or not Path(workspace_path).is_absolute():
        raise PollerError(f"task {task_id} has no absolute pull-request worktree path")
    if tracking_slug and not _within(Path(workspace_path), repository.worktree):
        raise PollerError(
            f"task {task_id} workspace does not match the configured route target "
            f"{repository.slug}"
        )
    if not isinstance(branch_name, str) or not branch_name.strip():
        raise PollerError(f"task {task_id} has no pull-request branch")
    assignee = task.get("assignee")
    if not isinstance(assignee, str) or not assignee.strip():
        assignee = policy.assignee

    return PullRequestContext(
        repository=repository,
        issue_number=int(issue_match.group("number")),
        pull_number=int(pull_match.group("number")),
        pull_url=pull_match.group(0),
        root_task_id=task_id,
        assignee=assignee.strip(),
        workspace_path=Path(workspace_path),
        branch_name=branch_name.strip(),
        tracking_slug=tracking_slug,
    )


def _within(path: Path, root: Path) -> bool:
    """True when *path* is *root* or lives beneath it (task worktrees nest)."""

    try:
        resolved, base = path.resolve(), root.resolve()
    except (OSError, RuntimeError):
        return False
    return resolved == base or base in resolved.parents


def _review_events(
    context: PullRequestContext,
    trusted_review_bots: Sequence[str],
    github_identity: str,
    runner: Runner,
    *,
    trusted_human_associations: Sequence[str] = tuple(TRUSTED_REVIEW_ASSOCIATIONS),
) -> list[ReviewEvent]:
    endpoint = (
        f"repos/{context.repository.slug}/issues/{context.pull_number}/"
        "timeline?per_page=100"
    )
    records = _github_api(runner, endpoint, headers=(GITHUB_TIMELINE_ACCEPT,))
    events: list[ReviewEvent] = []
    # Build a temporary policy view so trust helpers stay authoritative.
    trust_policy = Policy(
        schedule="unused",
        board="unused",
        assignee="unused",
        github_identity=github_identity,
        inference_provider="unused",
        inference_model="unused",
        worker_max_turns=1,
        required_label="unused",
        repositories=(context.repository,),
        trusted_review_bots=tuple(trusted_review_bots),
        trusted_human_associations=tuple(trusted_human_associations)
        or tuple(TRUSTED_REVIEW_ASSOCIATIONS),
    )
    for raw in records:
        if not isinstance(raw, dict) or raw.get("event") not in REVIEW_EVENT_KINDS:
            continue
        actor = raw.get("user")
        if not isinstance(actor, dict):
            actor = raw.get("actor")
        if not isinstance(actor, dict):
            continue
        login = actor.get("login")
        actor_type = actor.get("type")
        association = raw.get("author_association")
        if (
            not isinstance(login, str)
            or not login.strip()
            or login.casefold() == github_identity.casefold()
            or not isinstance(actor_type, str)
        ):
            continue
        trusted_human = is_trusted_human(
            actor_type=actor_type,
            author_association=association,
            policy=trust_policy,
        )
        trusted_bot = is_trusted_bot(
            actor_type=actor_type,
            login=login,
            policy=trust_policy,
        )
        if not trusted_human and not trusted_bot:
            continue
        event_id = raw.get("id")
        url = raw.get("html_url")
        timestamp = (
            raw.get("submitted_at")
            or raw.get("created_at")
            or raw.get("updated_at")
        )
        if (
            not isinstance(event_id, int)
            or isinstance(event_id, bool)
            or event_id < 1
            or not isinstance(url, str)
            or not url.startswith(context.pull_url)
            or not isinstance(timestamp, str)
            or not timestamp.strip()
        ):
            continue
        state = raw.get("state")
        if raw["event"] == "reviewed" and (
            not isinstance(state, str)
            or state.casefold() not in {"changes_requested", "commented"}
        ):
            continue
        events.append(
            ReviewEvent(
                event_id=event_id,
                kind=str(raw["event"]),
                state=str(state).lower() if isinstance(state, str) else "",
                actor=login.strip(),
                url=url.strip(),
                timestamp=timestamp.strip(),
            )
        )
    return sorted(events, key=lambda event: event.sort_key)


def _open_pull_urls(repository: Repository, runner: Runner) -> set[str]:
    query = urlencode({"state": "open", "per_page": "100"})
    records = _github_api(runner, f"repos/{repository.slug}/pulls?{query}")
    urls: set[str] = set()
    for raw in records:
        if not isinstance(raw, dict) or raw.get("state") != "open":
            continue
        url = raw.get("html_url")
        match = PULL_REQUEST_URL_RE.fullmatch(url.strip()) if isinstance(url, str) else None
        if match is not None and match.group("slug") == repository.slug:
            urls.add(match.group(0))
    return urls


def _review_task_body(context: PullRequestContext, event: ReviewEvent) -> str:
    return render_repair_task_body(
        pull_url=context.pull_url,
        event_kind=event.kind,
        event_state=event.state,
        event_actor=event.actor,
        event_url=event.url,
        routed=context.routed,
    )


def _create_review_task(
    context: PullRequestContext,
    event: ReviewEvent,
    parent_id: str,
    policy: Policy,
    runner: Runner,
) -> str:
    output = runner.run(
        [
            HERMES,
            "kanban",
            "--board",
            policy.board,
            "create",
            (
                f"{context.tracking_slug or context.repository.slug}"
                f"#{context.issue_number}: "
                f"review follow-up for PR #{context.pull_number}"
            ),
            "--body",
            _review_task_body(context, event),
            "--assignee",
            context.assignee,
            "--created-by",
            CREATED_BY,
            "--parent",
            parent_id,
            "--workspace",
            f"worktree:{context.workspace_path}",
            "--branch",
            context.branch_name,
            "--completion-contract",
            policy.kanban_completion_contract(context.repository.slug),
            *_kanban_max_runtime_args(policy),
            "--idempotency-key",
            event.idempotency_key(context),
            "--json",
        ]
    )
    try:
        task = json.loads(output)
        task_id = task["id"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise PollerError(
            f"Kanban create returned invalid review task JSON for {event.url}"
        ) from exc
    if not isinstance(task_id, str) or not task_id:
        raise PollerError(f"Kanban create returned invalid review task id for {event.url}")
    return task_id


def _repair_is_outstanding(policy: Policy, task_id: str, runner: Runner) -> bool:
    payload = _kanban_task(policy, task_id, runner)
    task = payload["task"]
    assert isinstance(task, dict)
    status = task.get("status")
    if not isinstance(status, str) or not status:
        raise PollerError(f"repair task {task_id} has no status")
    return status not in TERMINAL_TASK_STATUSES


def _reconcile_review_task(
    policy: Policy,
    connection: sqlite3.Connection,
    issue_url: str,
    root_task_id: str,
    open_pulls: dict[str, set[str]],
    runner: Runner,
) -> str | None:
    issue_match = ISSUE_URL_RE.fullmatch(issue_url)
    if issue_match is None:
        raise PollerError(f"ledger contains an invalid issue URL: {issue_url}")
    repository_slug = issue_match.group("slug")
    watch = _watch_state(connection, issue_url)
    if watch.pull_url is not None:
        watch_match = PULL_REQUEST_URL_RE.fullmatch(watch.pull_url)
        watch_slug = watch_match.group("slug") if watch_match else repository_slug
        if watch.pull_url not in open_pulls.get(watch_slug, ()):
            return None
    if watch.pull_url is None:
        # Terminal null discovery is not final: re-read the root task each
        # poll so late canonical metadata.pr_url or metadata.published_pr
        # can be adopted without a second watcher or ledger surgery. Absent
        # metadata stays quiet and leaves the null sentinel unchanged.
        payload = _kanban_task(policy, root_task_id, runner)
        context = _pull_request_context_from_payload(
            issue_url,
            root_task_id,
            policy,
            payload,
        )
        if context is None:
            task = payload["task"]
            assert isinstance(task, dict)
            if (
                task.get("status") in TERMINAL_TASK_STATUSES
                and not watch.discovery_complete
            ):
                _save_watch_discovery(
                    connection,
                    issue_url,
                    pull_url=None,
                    complete=True,
                )
            return None
    else:
        context = _pull_request_context(
            issue_url,
            root_task_id,
            policy,
            runner,
        )
    if context is None:
        return None
    if context.pull_url not in open_pulls.get(context.repository.slug, ()):
        # Keep a null discovery sentinel when late metadata points at a
        # closed/non-open same-repo PR so a later open URL can still be
        # adopted without ledger surgery.
        return None
    if watch.pull_url is None:
        _save_watch_discovery(
            connection,
            issue_url,
            pull_url=context.pull_url,
            complete=True,
        )
        watch = _watch_state(connection, issue_url)
    if (
        watch.last_repair_task_id is not None
        and _repair_is_outstanding(
            policy,
            watch.last_repair_task_id,
            runner,
        )
    ):
        return None
    events = [
        event
        for event in _review_events(
            context,
            policy.trusted_review_bots,
            policy.github_identity,
            runner,
            trusted_human_associations=policy.trusted_human_associations,
        )
        if watch.cursor is None or event.sort_key > watch.cursor
    ]
    if not events:
        return None
    event = events[-1]
    task_id = _create_review_task(
        context,
        event,
        watch.last_repair_task_id or context.root_task_id,
        policy,
        runner,
    )
    _save_review_progress(connection, issue_url, event, task_id)
    return task_id


class _TaskReadSnapshot:
    """One reconciliation's bounded Kanban reads; writes always pass through.

    Prefetch only show commands. Completed futures retain per-task failures so
    the existing serial reconciliation reports them without losing other work.
    A new snapshot each cycle preserves late terminal PR metadata discovery.
    """

    def __init__(self, runner: Runner, policy: Policy, task_ids: Sequence[str]):
        self.runner = runner
        self.reads: dict[tuple[str, ...], Future[str]] = {}
        unique_ids = list(dict.fromkeys(task_ids))
        reader = getattr(runner, 'read_tasks', None)
        batch = reader(policy.board, unique_ids) if callable(reader) and unique_ids else None
        if isinstance(batch, dict):
            for task_id in unique_ids:
                command = (HERMES, 'kanban', '--board', policy.board, 'show', task_id, '--json')
                future = Future()
                item = batch[task_id]
                if item.get('error'):
                    future.set_exception(PollerError(f'Kanban show failed for {task_id}; output withheld'))
                else:
                    future.set_result(item['output'])
                self.reads[command] = future
            return
        with ThreadPoolExecutor(max_workers=4) as pool:
            for task_id in dict.fromkeys(task_ids):
                command = (HERMES, "kanban", "--board", policy.board,
                           "show", task_id, "--json")
                self.reads[command] = pool.submit(runner.run, list(command))

    def run(self, command: Sequence[str]) -> str:
        future = self.reads.get(tuple(command))
        return future.result() if future is not None else self.runner.run(command)


def _task_reads_for_reconciliation(
    policy: Policy,
    ledger: Path,
    tracked_tasks: Sequence[tuple[str, str]],
    open_pulls: dict[str, set[str]],
    runner: Runner,
) -> Runner:
    task_ids: list[str] = []
    with closing(sqlite3.connect(ledger, timeout=30)) as connection, connection:
        for issue_url, root_task_id in tracked_tasks:
            match = ISSUE_URL_RE.fullmatch(issue_url)
            if match is None or match.group("slug") not in open_pulls:
                continue
            watch = _watch_state(connection, issue_url)
            if watch.pull_url is not None:
                watch_match = PULL_REQUEST_URL_RE.fullmatch(watch.pull_url)
                watch_slug = watch_match.group("slug") if watch_match else match.group("slug")
                if watch.pull_url not in open_pulls.get(watch_slug, ()):
                    continue
            task_ids.append(root_task_id)
            if watch.last_repair_task_id is not None:
                task_ids.append(watch.last_repair_task_id)
    return _TaskReadSnapshot(runner, policy, task_ids)


def reconcile_review_tasks(
    policy: Policy,
    ledger: Path,
    runner: Runner,
) -> tuple[list[str], list[str]]:
    task_ids: list[str] = []
    errors: list[str] = []
    tracked_tasks = _tracked_tasks(ledger)
    tracked_repositories = {
        match.group("slug")
        for issue_url, _ in tracked_tasks
        if (match := ISSUE_URL_RE.fullmatch(issue_url)) is not None
    }
    # A tracked issue may have its pull request in a configured route target.
    listed = {slug.casefold() for slug in tracked_repositories}
    listed |= {
        route.implementation_repository.casefold()
        for route in policy.issue_routes
        if route.tracking_repository.casefold() in listed
    }
    open_pulls: dict[str, set[str]] = {}
    for repository in policy.repositories:
        if repository.slug.casefold() not in listed:
            continue
        try:
            open_pulls[repository.slug] = _open_pull_urls(repository, runner)
        except PollerError as exc:
            errors.append(f"Failed to list open pull requests for {repository.slug}: {exc}")

    # Read outside write transactions, with bounded concurrency. Re-read watch
    # state under BEGIN IMMEDIATE below; newly referenced task IDs fall through
    # to a live read rather than using an unrelated or cross-cycle snapshot.
    runner = _task_reads_for_reconciliation(
        policy, ledger, tracked_tasks, open_pulls, runner
    )
    for issue_url, root_task_id in tracked_tasks:
        issue_match = ISSUE_URL_RE.fullmatch(issue_url)
        repository_slug = issue_match.group("slug") if issue_match is not None else None
        if repository_slug is not None and repository_slug not in open_pulls:
            continue
        connection = sqlite3.connect(ledger, timeout=30, isolation_level=None)
        try:
            _ensure_ledger(connection)
            connection.execute("BEGIN IMMEDIATE")
            task_id = _reconcile_review_task(
                policy,
                connection,
                issue_url,
                root_task_id,
                open_pulls,
                runner,
            )
            connection.execute("COMMIT")
            if task_id is not None:
                task_ids.append(task_id)
        except PollerError as exc:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            errors.append(
                f"Failed to reconcile pull-request reviews for {issue_url}: {exc}"
            )
            continue
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
    return task_ids, errors


def create_task_once(issue: Issue, policy: Policy, ledger: Path, runner: Runner) -> tuple[str, bool]:
    try:
        policy = for_issue(policy, issue.body)
    except ValueError as exc:
        raise PollerError(str(exc)) from exc
    ledger.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(ledger, timeout=30, isolation_level=None)
    try:
        _ensure_ledger(connection)
        connection.execute("BEGIN IMMEDIATE")
        # A retired (transferred) URL resolves to the one existing root.
        row = connection.execute(
            "SELECT task_id FROM issue_tasks WHERE issue_url = ?",
            (_current_issue_url(connection, issue.url),),
        ).fetchone()
        if row:
            connection.execute("COMMIT")
            return str(row[0]), False
        workspace = issue.workspace_repository
        if not workspace.worktree.is_dir():
            raise PollerError(f"allowlisted worktree is unavailable: {workspace.worktree}")
        git_state = runner.run(
            ["git", "-C", str(workspace.worktree), "rev-parse", "--is-inside-work-tree"]
        ).strip()
        if git_state != "true":
            raise PollerError(f"allowlisted worktree is not a Git repository: {workspace.worktree}")
        output = runner.run(
            [
                HERMES,
                "kanban",
                "--board",
                policy.board,
                "create",
                f"{issue.repository.slug}#{issue.number}: {issue.title}",
                "--body",
                _task_body(issue, policy),
                "--assignee",
                policy.assignee,
                "--created-by",
                CREATED_BY,
                "--workspace",
                f"worktree:{workspace.worktree}",
                "--branch",
                issue.branch,
                "--completion-contract",
                policy.kanban_completion_contract(workspace.slug),
                *_kanban_max_runtime_args(policy),
                "--idempotency-key",
                issue.url,
                "--json",
            ]
        )
        try:
            task = json.loads(output)
            task_id = task["id"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise PollerError(f"Kanban create returned invalid task JSON for {issue.url}") from exc
        if not isinstance(task_id, str) or not task_id:
            raise PollerError(f"Kanban create returned invalid task id for {issue.url}")
        connection.execute(
            "INSERT INTO issue_tasks(issue_url, task_id) VALUES (?, ?)", (issue.url, task_id)
        )
        connection.execute("COMMIT")
        return task_id, True
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


REVIEW_SCOPE_WORK = "work"
REVIEW_SCOPE_REVIEW_ONLY = "review"


@dataclass(frozen=True)
class ReviewRequest:
    repository: Repository
    pull_number: int
    head_sha: str
    request_id: int
    # ``work`` for an implementation-allowlist repository; ``review`` for a
    # repository admitted for requested-review intake only. Carried so the
    # distinction survives from discovery through task creation.
    scope: str = REVIEW_SCOPE_WORK

    @property
    def review_only(self) -> bool:
        return self.scope == REVIEW_SCOPE_REVIEW_ONLY

    @property
    def pull_url(self) -> str:
        return f"https://github.com/{self.repository.slug}/pull/{self.pull_number}"

    @property
    def request_url(self) -> str:
        return f"{self.pull_url}#event-{self.request_id}"

    @property
    def branch(self) -> str:
        name = self.repository.slug.rsplit("/", 1)[1].lower()
        return f"review/{name}-pr-{self.pull_number}-{self.request_id}"

    @property
    def branch_prefix(self) -> str:
        name = self.repository.slug.rsplit("/", 1)[1].lower()
        return f"review/{name}-pr-{self.pull_number}-"

    @property
    def idempotency_key(self) -> str:
        # GitHub's native review_requested event id identifies the request, so
        # a renewed request at an unchanged SHA is distinct from the old one.
        return (
            f"github-pr-review-request:{self.repository.slug}:"
            f"{self.pull_number}:{self.request_id}"
        )


def _requests_worker(raw: dict[str, object], identity: str) -> bool:
    reviewers = raw.get("requested_reviewers")
    if not isinstance(reviewers, list):
        return False
    return any(
        isinstance(item, dict)
        and isinstance(item.get("login"), str)
        and item["login"].casefold() == identity.casefold()
        for item in reviewers
    )


def _latest_request_id(
    repository: Repository, pull_number: int, identity: str, runner: Runner
) -> int:
    records = _github_api(
        runner,
        f"repos/{repository.slug}/issues/{pull_number}/events?per_page=100",
    )
    latest = 0
    for raw in records:
        if not isinstance(raw, dict) or raw.get("event") != "review_requested":
            continue
        reviewer = raw.get("requested_reviewer")
        event_id = raw.get("id")
        if (
            isinstance(reviewer, dict)
            and isinstance(reviewer.get("login"), str)
            and reviewer["login"].casefold() == identity.casefold()
            and isinstance(event_id, int)
            and not isinstance(event_id, bool)
        ):
            if event_id > latest:
                latest = event_id
    if latest < 1:
        raise PollerError(
            f"no review-request event for {identity} on {repository.slug}#{pull_number}"
        )
    return latest


def _review_intake_repositories(policy: Policy) -> list[tuple[Repository, str]]:
    """(repository, scope) pairs scanned for native requested reviews.

    The implementation allowlist keeps its ``work`` scope. Review-only
    repositories follow, never duplicating an allowlisted slug.
    """

    pairs: list[tuple[Repository, str]] = [
        (repository, REVIEW_SCOPE_WORK) for repository in policy.repositories
    ]
    seen = {repository.slug.casefold() for repository in policy.repositories}
    for repository in getattr(policy, "review_scope", ()):
        if repository.slug.casefold() in seen:
            continue
        seen.add(repository.slug.casefold())
        pairs.append((repository, REVIEW_SCOPE_REVIEW_ONLY))
    return pairs


def list_review_requests(
    policy: Policy, runner: Runner
) -> tuple[list[ReviewRequest], list[str], list[str]]:
    """Find open PRs with a pending request for the worker.

    Scans the implementation allowlist plus any review-only scope.
    """

    requests: list[ReviewRequest] = []
    warnings: list[str] = []
    errors: list[str] = []
    for repository, scope in _review_intake_repositories(policy):
        query = urlencode({"state": "open", "per_page": "100"})
        try:
            records = _github_api(runner, f"repos/{repository.slug}/pulls?{query}")
        except PollerError as exc:
            errors.append(f"Failed to list review requests for {repository.slug}: {exc}")
            continue
        for raw in records:
            if (
                not isinstance(raw, dict)
                or raw.get("state") != "open"
                or not _requests_worker(raw, policy.github_identity)
            ):
                continue
            number = raw.get("number")
            head = raw.get("head")
            sha = head.get("sha") if isinstance(head, dict) else None
            if (
                not isinstance(number, int)
                or isinstance(number, bool)
                or number < 1
                or not isinstance(sha, str)
                or not re.fullmatch(r"[0-9a-fA-F]{40}", sha)
            ):
                warnings.append(f"Skipped malformed review request from {repository.slug}.")
                continue
            try:
                request_id = _latest_request_id(
                    repository, number, policy.github_identity, runner
                )
            except PollerError as exc:
                errors.append(f"Failed to read review request for {repository.slug}#{number}: {exc}")
                continue
            requests.append(
                ReviewRequest(repository, number, sha.lower(), request_id, scope)
            )
    return requests, warnings, errors


def create_review_task(
    request: ReviewRequest,
    policy: Policy,
    runner: Runner,
    parents: Sequence[str] = (),
) -> str:
    """Submit one ordinary Kanban review task; the idempotency key reuses it."""

    policy = for_role(policy, "reviewer")
    repository = request.repository
    # Re-validate scope at task creation: the request must still be inside
    # the exact scope it claims, so a review-only repository can never ride
    # in as implementation authority (or the reverse) after discovery.
    if request.review_only:
        configured = policy.review_repository_for(repository.slug)
    elif request.scope == REVIEW_SCOPE_WORK:
        configured = policy.repository_for(repository.slug)
    else:
        configured = None
    if configured is None:
        raise PollerError(
            f"review request repository is outside the configured {request.scope} scope"
        )
    # Bind the request to the configured checkout too, not only the slug: a
    # request carrying a different existing checkout (including a path that
    # changed in policy between discovery and creation) must not be queued.
    if (
        configured.slug.casefold() != repository.slug.casefold()
        or configured.worktree.resolve(strict=False) != repository.worktree.resolve(strict=False)
    ):
        raise PollerError(
            f"review request checkout does not match the configured {request.scope} "
            f"scope checkout for {configured.slug}"
        )
    if not repository.worktree.is_dir():
        raise PollerError(f"allowlisted worktree is unavailable: {repository.worktree}")
    git_state = runner.run(
        ["git", "-C", str(repository.worktree), "rev-parse", "--is-inside-work-tree"]
    ).strip()
    if git_state != "true":
        raise PollerError(f"allowlisted worktree is not a Git repository: {repository.worktree}")
    # No --completion-contract: a review returns a verdict, not a published PR.
    output = runner.run(
        [
            HERMES,
            "kanban",
            "--board",
            policy.board,
            "create",
            f"{repository.slug}: review PR #{request.pull_number}",
            "--body",
            render_review_task_body(
                pull_url=request.pull_url,
                head_sha=request.head_sha,
                request_url=request.request_url,
                policy=policy,
                review_only_repository=repository.slug if request.review_only else "",
            ),
            "--assignee",
            policy.assignee,
            *(arg for parent in parents for arg in ("--parent", parent)),
            "--created-by",
            CREATED_BY,
            "--workspace",
            f"worktree:{repository.worktree}",
            "--branch",
            request.branch,
            *_kanban_max_runtime_args(policy),
            "--idempotency-key",
            request.idempotency_key,
            "--json",
        ]
    )
    try:
        task_id = json.loads(output)["id"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise PollerError(f"Kanban create returned invalid task JSON for {request.pull_url}") from exc
    if not isinstance(task_id, str) or not task_id:
        raise PollerError(f"Kanban create returned invalid task id for {request.pull_url}")
    return task_id


# Kanban statuses of a finished review attempt. A blocked attempt is NOT
# finished: supported unblock/retry can return it to ready, so it keeps
# gating any later request for the same pull request.
_FINISHED_REVIEW_STATUSES = frozenset({"done", "archived"})

REVIEW_STATE_VERDICTS = frozenset({"APPROVED", "CHANGES_REQUESTED"})


def _open_review_attempts(policy: Policy, runner: Runner) -> list[tuple[str, str]]:
    """(task id, branch) of unfinished review tasks (existing Kanban list)."""

    output = runner.run(
        [
            HERMES,
            "kanban",
            "--board",
            policy.board,
            "list",
            "--json",
            # Preserve predecessor dependencies across role migrations.
            *([] if policy.worker_roles else ["--assignee", policy.assignee]),
        ]
    )
    try:
        tasks = json.loads(output)
    except json.JSONDecodeError as exc:
        raise PollerError("Kanban list returned invalid JSON") from exc
    if not isinstance(tasks, list):
        raise PollerError("Kanban list returned invalid task data")
    return [
        (task["id"], task["branch_name"])
        for task in tasks
        if isinstance(task, dict)
        and task.get("created_by") == CREATED_BY
        and isinstance(task.get("id"), str)
        and isinstance(task.get("branch_name"), str)
        and task["branch_name"].startswith("review/")
        and task.get("status") not in _FINISHED_REVIEW_STATUSES
    ]


def review_correlation_marker(request_url: str) -> str:
    """Line a worker puts in its review body to bind it to one request."""

    return f"Helmet-Review-Request: {request_url}"


def select_matching_review(
    reviews: Sequence[object], identity: str, request_url: str
) -> dict[str, object] | None:
    """The submitted formal verdict that answers exactly this request, if any.

    Only a review by ``identity`` whose state is a verdict (never COMMENTED,
    PENDING or DISMISSED), that names a commit, and whose body carries this
    request's correlation marker qualifies. Timestamps are never consulted, so
    a late verdict for an older request at the same SHA is not adopted.
    """

    marker = review_correlation_marker(request_url)
    matches = [
        review
        for review in reviews
        if isinstance(review, dict)
        and isinstance(review.get("user"), dict)
        and isinstance(review["user"].get("login"), str)
        and review["user"]["login"].casefold() == identity.casefold()
        and review.get("state") in REVIEW_STATE_VERDICTS
        and isinstance(review.get("commit_id"), str)
        and review["commit_id"]
        and isinstance(review.get("body"), str)
        and any(line.strip() == marker for line in review["body"].splitlines())
    ]
    return matches[-1] if matches else None


def reconcile_review_requests(
    policy: Policy, runner: Runner
) -> tuple[list[tuple[ReviewRequest, str]], list[str], list[str]]:
    requests, warnings, errors = list_review_requests(policy, runner)
    assigned: list[tuple[ReviewRequest, str]] = []
    if not requests:
        return assigned, warnings, errors
    try:
        attempts = _open_review_attempts(policy, runner)
    except PollerError as exc:
        errors.append(f"Failed to read active review tasks: {exc}")
        return assigned, warnings, errors
    for request in requests:
        # Record every observed request now: GitHub drops the worker from
        # requested_reviewers once it submits, so a deferred request would be
        # lost. Earlier unfinished attempts for the same PR (running, queued,
        # or blocked-but-recoverable) become Kanban parents, so only one
        # attempt is executable at a time and an unblocked predecessor runs
        # before, never beside, the renewed request. The same request always
        # reuses its task (idempotency key); a push needs no new task.
        parents = [
            task_id
            for task_id, branch in attempts
            if branch.startswith(request.branch_prefix) and branch != request.branch
        ]
        try:
            assigned.append((request, create_review_task(request, policy, runner, parents)))
        except PollerError as exc:
            errors.append(f"Failed to queue review of {request.pull_url}: {exc}")
    return assigned, warnings, errors


def run_once(policy: Policy, ledger: Path, runner: Runner) -> PollResult:
    verify_identity(policy, runner)
    issues, warnings, errors = list_eligible_issues(policy, runner)
    created: list[tuple[Issue, str]] = []
    for issue in issues:
        try:
            task_id, is_new = create_task_once(issue, policy, ledger, runner)
        except PollerError as exc:
            errors.append(f"Failed to queue {issue.url}: {exc}")
            continue
        if is_new:
            created.append((issue, task_id))
    _, review_errors = reconcile_review_tasks(policy, ledger, runner)
    errors.extend(review_errors)
    request_tasks, request_warnings, request_errors = reconcile_review_requests(
        policy, runner
    )
    warnings.extend(request_warnings)
    errors.extend(request_errors)
    return PollResult(
        created=created,
        warnings=warnings,
        errors=errors,
        review_tasks=request_tasks,
    )


def _with_enrollment_review_scope(policy: Policy, directory: Path | None) -> Policy:
    """Overlay review-only enrollment receipts when a directory is configured.

    The poller reads no default home directory: only an explicit flag or the
    ``HERMES_HELMET_ENROLLMENT_DIR`` variable opts in, so existing
    installations behave exactly as before.
    """

    import os

    if directory is None:
        value = os.environ.get("HERMES_HELMET_ENROLLMENT_DIR")
        if not value:
            return policy
        directory = Path(value)
    # Imported here: repo_enroll imports this module for its URL patterns.
    from hermes_helmet import repo_enroll

    try:
        return repo_enroll.with_review_scope(policy, repo_enroll.EnrollmentStore(directory))
    except OSError as exc:
        raise PollerError(f"enrollment receipts are unreadable: {directory}") from exc


def main(argv: Sequence[str] | None = None, *, policy_loader=None, poll=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument(
        "--enrollment-dir",
        type=Path,
        default=None,
        help=(
            "Directory of named-request enrollment receipts. When given (or "
            "when HERMES_HELMET_ENROLLMENT_DIR is set), review-only receipts "
            "that the policy still authorizes join review-request intake. "
            "They never join issue implementation or repair dispatch."
        ),
    )
    args = parser.parse_args(argv)
    try:
        policy = (policy_loader or load_policy)(args.config)
        policy = _with_enrollment_review_scope(policy, args.enrollment_dir)
        result = (poll or run_once)(policy, args.ledger, SubprocessRunner())
    except PollerError as exc:
        print(f"GitHub issue poller failed: {exc}", file=sys.stderr)
        return 1
    for issue, task_id in result.created:
        print(f"Queued {issue.url} as Kanban task {task_id}.")
    for request, task_id in result.review_tasks:
        print(f"Queued review of {request.pull_url} as Kanban task {task_id}.")
    for warning in result.warnings:
        print(f"Warning: {warning}")
    for error in result.errors:
        print(f"GitHub issue poller failed: {error}", file=sys.stderr)
    return 1 if result.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
