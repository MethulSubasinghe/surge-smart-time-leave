"""
Unified Worktool Activity Log Fetcher (`WorktoolAPI.fetchActivityLogs()`).

Respects each employee's UserPrivacySetting toggles:
- `timesheet_suggestions_enabled` (master switch)
- `jira_enabled` -> Jira Cloud issues, transitions, and worklogs
- `github_enabled` -> GitHub commits and PRs in linked organization repos
- `calendar_enabled` -> Google Calendar & Outlook Calendar events strictly inside the employee's 'Surge' calendar/group
"""

import base64
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.security import decrypt_secret, encrypt_secret
from app.modules.identity.contracts import identity_contract
from app.modules.integrations.calendar_oauth import (
    discover_surge_calendars,
    get_calendar_filter_keyword,
    refresh_calendar_access_token,
)
from app.modules.integrations.models import (
    ConnectionStatus,
    UserCalendarConnection,
    WorktoolProvider,
)
from app.modules.integrations.repository import integrations_repo


@dataclass(frozen=True)
class RawActivityLogDTO:
    provider: str  # jira | github | google_calendar | outlook_calendar
    external_id: str
    title: str
    project_hint: str  # Jira project key (e.g. SCRUM) or GitHub repo full_name or ""
    activity_date: date
    started_at: datetime
    ended_at: datetime | None = None
    duration_minutes: int | None = None
    url: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ActivityFetchResult:
    suggestions_enabled: bool
    enabled_sources: list[str]
    logs: list[RawActivityLogDTO]
    warnings: list[str]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_adf_text(node: Any) -> str:
    """Flattens Atlassian Document Format (ADF) or plain strings into clean text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        if node.get("type") == "text":
            return str(node.get("text") or "")
        parts = [_extract_adf_text(child) for child in (node.get("content") or [])]
        sep = "\n" if node.get("type") in ("doc", "paragraph", "bulletList", "orderedList", "listItem") else ""
        return sep.join(p for p in parts if p).strip()
    if isinstance(node, list):
        return " ".join(_extract_adf_text(item) for item in node if item).strip()
    return ""


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    # Handle Jira timestamps like 2026-12-18T10:30:00.000+0530
    if len(cleaned) >= 5 and (cleaned[-5] in ("+", "-")) and cleaned[-3] != ":":
        cleaned = f"{cleaned[:-2]}:{cleaned[-2:]}"
    try:
        dt = datetime.fromisoformat(cleaned)
        return _as_utc(dt)
    except ValueError:
        return None


def _ensure_valid_calendar_token(
    db: Session, conn: UserCalendarConnection, provider: WorktoolProvider
) -> str | None:
    if not conn.access_token_encrypted:
        return None
    access_token = decrypt_secret(conn.access_token_encrypted)
    expires_at = _as_utc(conn.token_expires_at)
    if expires_at is not None and expires_at <= _utcnow():
        if not conn.refresh_token_encrypted:
            return None
        refresh_token = decrypt_secret(conn.refresh_token_encrypted)
        refreshed = refresh_calendar_access_token(db, provider, refresh_token)
        if refreshed is None:
            return None
        new_access, new_refresh, new_exp = refreshed
        conn.access_token_encrypted = encrypt_secret(new_access)
        conn.refresh_token_encrypted = encrypt_secret(new_refresh)
        conn.token_expires_at = new_exp
        db.flush()
        return new_access
    return access_token


def _fetch_jira_logs(
    db: Session,
    *,
    user_email: str,
    jira_account_id: str,
    start_date: date,
    end_date: date,
    allowed_project_keys: list[str] | None,
) -> tuple[list[RawActivityLogDTO], list[str]]:
    logs: list[RawActivityLogDTO] = []
    warnings: list[str] = []

    row = integrations_repo.get_by_provider(db, WorktoolProvider.JIRA.value)
    if (
        row is None
        or row.status != ConnectionStatus.CONNECTED.value
        or not row.secret_encrypted
        or not row.base_url
        or not row.account_email
    ):
        return logs, warnings

    secret = decrypt_secret(row.secret_encrypted)
    basic = base64.b64encode(f"{row.account_email}:{secret}".encode("utf-8")).decode("ascii")
    headers = {
        "Authorization": f"Basic {basic}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    base_url = row.base_url.rstrip("/")

    start_dt = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(end_date, time.max, tzinfo=timezone.utc)
    norm_email = user_email.strip().lower()

    def _find_exact_email_jira_user(matches: list[dict[str, Any]]) -> str:
        # Strict identity matching ONLY: match by exact emailAddress, NEVER by displayName alone
        # so separate accounts belonging to people with the same name never cross-contaminate.
        if not norm_email:
            return ""
        for m in matches:
            if not isinstance(m, dict):
                continue
            if m.get("accountType") not in (None, "", "atlassian"):
                continue
            acct_id = str(m.get("accountId") or "").strip()
            if not acct_id:
                continue
            if str(m.get("emailAddress") or "").strip().lower() == norm_email:
                return acct_id
        return ""

    try:
        with httpx.Client(timeout=10.0) as client:
            resolved_account_id = jira_account_id.strip()
            if not resolved_account_id and norm_email:
                u_resp = client.get(
                    f"{base_url}/rest/api/3/user/search",
                    params={"query": norm_email},
                    headers=headers,
                )
                if u_resp.status_code == 200 and isinstance(u_resp.json(), list):
                    resolved_account_id = _find_exact_email_jira_user(u_resp.json())

            # FAIL CLOSED: If this employee does not have a verified Jira account (either linked
            # jira_account_id or exact email match), NEVER pull issues from any other account.
            if not resolved_account_id:
                return logs, warnings

            jql_parts = [
                f'updated >= "{start_date.isoformat()}"',
                f'updated <= "{end_date.isoformat()} 23:59"',
                f'(assignee = "{resolved_account_id}" OR worklogAuthor = "{resolved_account_id}" OR reporter = "{resolved_account_id}")',
            ]
            if allowed_project_keys:
                keys_csv = ", ".join(f'"{k.upper()}"' for k in allowed_project_keys)
                jql_parts.append(f"project in ({keys_csv})")
            jql = " AND ".join(jql_parts) + " ORDER BY updated DESC"

            # Jira Cloud current endpoint (/rest/api/3/search/jql), with fallback to /rest/api/3/search
            search_resp = client.post(
                f"{base_url}/rest/api/3/search/jql",
                headers=headers,
                json={
                    "jql": jql,
                    "maxResults": 50,
                    "expand": "changelog",
                    "fields": [
                        "summary",
                        "project",
                        "status",
                        "issuetype",
                        "priority",
                        "updated",
                        "created",
                        "assignee",
                        "reporter",
                        "worklog",
                    ],
                },
            )
            if search_resp.status_code in (404, 405, 410):
                search_resp = client.get(
                    f"{base_url}/rest/api/3/search",
                    params={
                        "jql": jql,
                        "maxResults": 50,
                        "expand": "changelog",
                        "fields": "summary,project,status,issuetype,priority,updated,created,assignee,reporter,worklog",
                    },
                    headers=headers,
                )

            if search_resp.status_code != 200:
                warnings.append(f"Jira activity query returned HTTP {search_resp.status_code}.")
                return logs, warnings

            issues = search_resp.json().get("issues") or []
            for issue in issues:
                issue_key = str(issue.get("key") or "").strip()
                fields = issue.get("fields") or {}
                summary = str(fields.get("summary") or issue_key).strip()
                proj_obj = fields.get("project") or {}
                proj_key = str(proj_obj.get("key") or (issue_key.split("-")[0] if "-" in issue_key else "")).upper()
                proj_name = str(proj_obj.get("name") or proj_key).strip()
                issue_status = str((fields.get("status") or {}).get("name") or "").strip()
                issue_type = str((fields.get("issuetype") or {}).get("name") or "").strip()
                issue_priority = str((fields.get("priority") or {}).get("name") or "").strip()
                assignee_obj = fields.get("assignee") or {}
                assignee_id = str(assignee_obj.get("accountId") or "").strip()
                assignee_name = str(assignee_obj.get("displayName") or "").strip()
                reporter_id = str((fields.get("reporter") or {}).get("accountId") or "").strip()
                issue_url = f"{base_url}/browse/{issue_key}" if issue_key else base_url

                # 1. Explicit Jira worklogs authored strictly by this user inside date window
                wl_container = fields.get("worklog") or {}
                worklogs = wl_container.get("worklogs") or []
                added_worklog = False
                for wl in worklogs:
                    author = wl.get("author") or {}
                    author_id = str(author.get("accountId") or "").strip()
                    author_email = str(author.get("emailAddress") or "").strip().lower()
                    author_name = str(author.get("displayName") or "").strip()
                    is_own_worklog = (
                        (author_id and author_id == resolved_account_id)
                        or (norm_email and author_email == norm_email)
                    )
                    if not is_own_worklog:
                        continue
                    started = _parse_iso_dt(wl.get("started"))
                    seconds = int(wl.get("timeSpentSeconds") or 0)
                    if started and start_dt <= started <= end_dt and seconds > 0:
                        mins = max(1, round(seconds / 60))
                        time_spent_label = str(wl.get("timeSpent") or f"{mins}m").strip()
                        wl_comment = _extract_adf_text(wl.get("comment"))[:500]
                        detail_text = f"Logged {time_spent_label} on {issue_key}"
                        if wl_comment:
                            detail_text = f"{detail_text}: {wl_comment}"
                        logs.append(
                            RawActivityLogDTO(
                                provider="jira",
                                external_id=f"jira:wl:{wl.get('id', issue_key)}",
                                title=f"[{issue_key}] {summary}",
                                project_hint=proj_key,
                                activity_date=started.date(),
                                started_at=started,
                                ended_at=started.replace() if seconds <= 0 else datetime.fromtimestamp(
                                    started.timestamp() + seconds, tz=timezone.utc
                                ),
                                duration_minutes=mins,
                                url=issue_url,
                                metadata={
                                    "issue_key": issue_key,
                                    "kind": "worklog",
                                    "author": author_name,
                                    "project_name": proj_name,
                                    "status": issue_status,
                                    "issue_type": issue_type,
                                    "priority": issue_priority,
                                    "time_spent": time_spent_label,
                                    "comment": wl_comment,
                                    "detail": detail_text,
                                },
                            )
                        )
                        added_worklog = True

                # 2. Jira changelog events:
                #    - All changes authored by this user (role: "both" if assignee else "actor")
                #    - Status transitions authored by others on issues assigned to this user (role: "assignee")
                #      so a PM/QA moving your ticket out of "In Progress" properly closes the time window.
                is_assignee = bool(assignee_id and assignee_id == resolved_account_id)
                changelog = issue.get("changelog") or {}
                histories = changelog.get("histories") or []
                added_history = False
                for hist in histories:
                    h_author = hist.get("author") or {}
                    h_author_id = str(h_author.get("accountId") or "").strip()
                    h_author_email = str(h_author.get("emailAddress") or "").strip().lower()
                    h_author_name = str(h_author.get("displayName") or "").strip()
                    is_own_history = (
                        (h_author_id and h_author_id == resolved_account_id)
                        or (norm_email and h_author_email == norm_email)
                    )
                    items = hist.get("items") or []
                    has_status_change = any(
                        str(it.get("field") or "").strip().lower() == "status" for it in items
                    )
                    if is_own_history:
                        role = "both" if is_assignee else "actor"
                    elif is_assignee and has_status_change:
                        role = "assignee"
                    else:
                        continue
                    h_dt = _parse_iso_dt(hist.get("created"))
                    if h_dt and start_dt <= h_dt <= end_dt:
                        changes_list = [
                            {
                                "field": str(it.get("field") or "field"),
                                "from": str(it.get("fromString") or "None"),
                                "to": str(it.get("toString") or "None"),
                            }
                            for it in items[:8]
                        ]
                        change_desc = "; ".join(
                            f"{c['field']}: {c['from']} -> {c['to']}" for c in changes_list
                        )
                        logs.append(
                            RawActivityLogDTO(
                                provider="jira",
                                external_id=f"jira:hist:{issue_key}:{hist.get('id', h_dt.isoformat())}",
                                title=f"[{issue_key}] {summary}",
                                project_hint=proj_key,
                                activity_date=h_dt.date(),
                                started_at=h_dt,
                                ended_at=None,
                                duration_minutes=None,
                                url=issue_url,
                                metadata={
                                    "issue_key": issue_key,
                                    "kind": "changelog",
                                    "role": role,
                                    "author": h_author_name,
                                    "project_name": proj_name,
                                    "status": issue_status,
                                    "issue_type": issue_type,
                                    "priority": issue_priority,
                                    "change": change_desc,
                                    "changes": changes_list,
                                    "detail": change_desc or f"Updated issue {issue_key}",
                                },
                            )
                        )
                        added_history = True

                # 3. Issue update timestamp fallback ONLY if this user is the assignee (or reporter when unassigned)
                if not added_worklog and not added_history:
                    owns_issue = (
                        assignee_id == resolved_account_id
                        or (not assignee_id and reporter_id == resolved_account_id)
                    )
                    updated_dt = _parse_iso_dt(fields.get("updated")) if owns_issue else None
                    if updated_dt and start_dt <= updated_dt <= end_dt:
                        detail_text = (
                            f"Issue {issue_key} updated (Status: {issue_status})"
                            if issue_status
                            else f"Issue {issue_key} updated"
                        )
                        logs.append(
                            RawActivityLogDTO(
                                provider="jira",
                                external_id=f"jira:issue:{issue_key}:{updated_dt.date().isoformat()}",
                                title=f"[{issue_key}] {summary}",
                                project_hint=proj_key,
                                activity_date=updated_dt.date(),
                                started_at=updated_dt,
                                ended_at=None,
                                duration_minutes=None,
                                url=issue_url,
                                metadata={
                                    "issue_key": issue_key,
                                    "kind": "issue_update",
                                    "author": assignee_name,
                                    "project_name": proj_name,
                                    "status": issue_status,
                                    "issue_type": issue_type,
                                    "priority": issue_priority,
                                    "detail": detail_text,
                                },
                            )
                        )
    except httpx.HTTPError as exc:
        warnings.append(f"Jira activity fetch unreachable ({exc.__class__.__name__}).")

    return logs, warnings


def _fetch_github_logs(
    db: Session,
    *,
    user_email: str,
    github_username: str,
    start_date: date,
    end_date: date,
    repo_full_names: list[str],
) -> tuple[list[RawActivityLogDTO], list[str]]:
    logs: list[RawActivityLogDTO] = []
    warnings: list[str] = []

    row = integrations_repo.get_by_provider(db, WorktoolProvider.GITHUB.value)
    if (
        row is None
        or row.status != ConnectionStatus.CONNECTED.value
        or not row.secret_encrypted
        or not row.organization_name
    ):
        return logs, warnings

    gh_user = github_username.strip().lstrip("@").lower()
    norm_email = user_email.strip().lower()
    if not gh_user and not norm_email:
        return logs, warnings

    secret = decrypt_secret(row.secret_encrypted)
    headers = {
        "Authorization": f"Bearer {secret}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    target_repos = list(dict.fromkeys(r.strip() for r in repo_full_names if r.strip()))
    if not target_repos:
        cached = (row.config_json or {}).get("discovered_resources") or []
        target_repos = [str(r) for r in cached[:8] if r]

    start_iso = datetime.combine(start_date, time.min, tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    end_iso = datetime.combine(end_date, time.max, tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    start_dt = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(end_date, time.max, tzinfo=timezone.utc)

    try:
        with httpx.Client(timeout=10.0) as client:
            for full_name in target_repos:
                repo_path = full_name if "/" in full_name else f"{row.organization_name}/{full_name}"

                # 1. Commits in date window across active branches (deduped by SHA)
                branch_names: list[str | None] = []
                b_resp = client.get(
                    f"https://api.github.com/repos/{repo_path}/branches",
                    params={"per_page": 10},
                    headers=headers,
                )
                if b_resp.status_code == 200 and isinstance(b_resp.json(), list):
                    branch_names = [
                        str(b.get("name") or "").strip()
                        for b in b_resp.json()
                        if str(b.get("name") or "").strip()
                    ]
                if not branch_names:
                    branch_names = [None]

                seen_shas: set[str] = set()
                permission_warned = False
                for branch_name in branch_names:
                    params: dict[str, Any] = {"since": start_iso, "until": end_iso, "per_page": 100}
                    if branch_name:
                        params["sha"] = branch_name
                    c_resp = client.get(
                        f"https://api.github.com/repos/{repo_path}/commits",
                        params=params,
                        headers=headers,
                    )
                    if c_resp.status_code == 200 and isinstance(c_resp.json(), list):
                        for item in c_resp.json():
                            full_sha = str(item.get("sha") or "")
                            if not full_sha or full_sha in seen_shas:
                                continue
                            commit_obj = item.get("commit") or {}
                            author_obj = commit_obj.get("author") or {}
                            gh_author = str((item.get("author") or {}).get("login") or "").strip()
                            c_email = str(author_obj.get("email") or "").strip().lower()
                            matches_handle = bool(gh_user and gh_author.lower() == gh_user)
                            matches_email = bool(norm_email and c_email == norm_email)
                            if not (matches_handle or matches_email):
                                continue
                            c_dt = _parse_iso_dt(author_obj.get("date"))
                            if not c_dt or not (start_dt <= c_dt <= end_dt):
                                continue
                            seen_shas.add(full_sha)
                            sha = full_sha[:10]
                            full_msg = str(commit_obj.get("message") or "Commit").strip()
                            msg = full_msg.splitlines()[0][:140]
                            author_name = str(author_obj.get("name") or gh_author or "").strip()
                            logs.append(
                                RawActivityLogDTO(
                                    provider="github",
                                    external_id=f"gh:commit:{repo_path}:{sha}",
                                    title=f"{repo_path.split('/')[-1]}: {msg}",
                                    project_hint=repo_path,
                                    activity_date=c_dt.date(),
                                    started_at=c_dt,
                                    ended_at=None,
                                    duration_minutes=None,
                                    url=str(item.get("html_url") or ""),
                                    metadata={
                                        "repo": repo_path,
                                        "sha": sha,
                                        "branch": branch_name or "",
                                        "kind": "commit",
                                        "author": author_name,
                                        "author_login": gh_author,
                                        "commit_message": full_msg[:1000],
                                        "detail": full_msg[:1000],
                                    },
                                )
                            )
                    elif c_resp.status_code == 403 and not permission_warned:
                        permission_warned = True
                        warnings.append(
                            f"GitHub token lacks Contents:Read permission on {repo_path}."
                        )

                # 2. Pull requests updated in date window
                pr_resp = client.get(
                    f"https://api.github.com/repos/{repo_path}/pulls",
                    params={"state": "all", "sort": "updated", "direction": "desc", "per_page": 25},
                    headers=headers,
                )
                if pr_resp.status_code == 200 and isinstance(pr_resp.json(), list):
                    for pr in pr_resp.json():
                        pr_author = str((pr.get("user") or {}).get("login") or "").lower()
                        if not gh_user or pr_author != gh_user:
                            continue
                        pr_dt = _parse_iso_dt(pr.get("updated_at") or pr.get("created_at"))
                        if not pr_dt or not (start_dt <= pr_dt <= end_dt):
                            continue
                        pr_num = pr.get("number")
                        title = str(pr.get("title") or f"PR #{pr_num}")[:140]
                        pr_state = "merged" if pr.get("merged_at") else str(pr.get("state") or "open")
                        head_ref = str((pr.get("head") or {}).get("ref") or "")
                        base_ref = str((pr.get("base") or {}).get("ref") or "")
                        branch_summary = f"{head_ref} -> {base_ref}" if head_ref and base_ref else head_ref
                        pr_body = str(pr.get("body") or "").strip()[:800]
                        logs.append(
                            RawActivityLogDTO(
                                provider="github",
                                external_id=f"gh:pr:{repo_path}:{pr_num}",
                                title=f"PR #{pr_num}: {title}",
                                project_hint=repo_path,
                                activity_date=pr_dt.date(),
                                started_at=pr_dt,
                                ended_at=None,
                                duration_minutes=None,
                                url=str(pr.get("html_url") or ""),
                                metadata={
                                    "repo": repo_path,
                                    "pr_number": pr_num,
                                    "kind": "pull_request",
                                    "author": pr_author,
                                    "state": pr_state,
                                    "branch": branch_summary,
                                    "description": pr_body,
                                    "detail": pr_body or f"Pull Request #{pr_num} ({pr_state})",
                                },
                            )
                        )
    except httpx.HTTPError as exc:
        warnings.append(f"GitHub activity fetch unreachable ({exc.__class__.__name__}).")

    return logs, warnings


def _fetch_google_surge_calendar_logs(
    db: Session,
    *,
    conn: UserCalendarConnection,
    start_date: date,
    end_date: date,
) -> tuple[list[RawActivityLogDTO], list[str]]:
    logs: list[RawActivityLogDTO] = []
    warnings: list[str] = []

    access_token = _ensure_valid_calendar_token(db, conn, WorktoolProvider.GOOGLE_CALENDAR)
    if not access_token:
        warnings.append("Google Calendar session expired — please reconnect in Account & Privacy.")
        return logs, warnings

    calendar_ids = list(conn.surge_calendar_ids_json or [])
    if not calendar_ids and conn.surge_calendar_id:
        calendar_ids = [conn.surge_calendar_id]
    if not calendar_ids:
        kw = get_calendar_filter_keyword(db, WorktoolProvider.GOOGLE_CALENDAR)
        match = discover_surge_calendars(WorktoolProvider.GOOGLE_CALENDAR, access_token, kw)
        calendar_ids = match.calendar_ids
        if calendar_ids:
            conn.surge_calendar_ids_json = calendar_ids
            conn.surge_calendar_id = calendar_ids[0]
            conn.surge_calendar_name = match.display_name
            conn.last_sync_message = match.message
            db.flush()
    if not calendar_ids:
        warnings.append("No Google Calendar named 'Surge' found on this account.")
        return logs, warnings

    time_min = datetime.combine(start_date, time.min, tzinfo=timezone.utc).isoformat()
    time_max = datetime.combine(end_date, time.max, tzinfo=timezone.utc).isoformat()
    now_utc = _utcnow()

    try:
        with httpx.Client(timeout=10.0) as client:
            for cal_id in calendar_ids:
                resp = client.get(
                    f"https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events",
                    params={
                        "timeMin": time_min,
                        "timeMax": time_max,
                        "singleEvents": "true",
                        "orderBy": "startTime",
                        "maxResults": 100,
                    },
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if resp.status_code != 200:
                    warnings.append(f"Google Calendar events query returned HTTP {resp.status_code}.")
                    continue
                for ev in resp.json().get("items") or []:
                    if ev.get("status") == "cancelled":
                        continue
                    start_raw = (ev.get("start") or {}).get("dateTime")
                    end_raw = (ev.get("end") or {}).get("dateTime")
                    if not start_raw or not end_raw:
                        # Skip all-day reminders with no timed duration
                        continue
                    s_dt = _parse_iso_dt(start_raw)
                    e_dt = _parse_iso_dt(end_raw)
                    if not s_dt or not e_dt or e_dt <= s_dt:
                        continue
                    # Only include Surge calendar events AFTER they have completed
                    if e_dt > now_utc:
                        continue
                    # Skip if employee explicitly declined the invite
                    attendees = ev.get("attendees") or []
                    self_att = next((a for a in attendees if a.get("self")), None)
                    response_status = (
                        str(self_att.get("responseStatus") or "accepted").strip()
                        if self_att
                        else "accepted"
                    )
                    if response_status.casefold() == "declined":
                        continue
                    mins = max(1, round((e_dt - s_dt).total_seconds() / 60))
                    title = str(ev.get("summary") or "Surge Calendar Event").strip()
                    ev_desc = str(ev.get("description") or "").strip()[:800]
                    ev_location = str(ev.get("location") or "").strip()
                    organizer_obj = ev.get("organizer") or {}
                    organizer_label = str(
                        organizer_obj.get("displayName") or organizer_obj.get("email") or ""
                    ).strip()
                    logs.append(
                        RawActivityLogDTO(
                            provider="google_calendar",
                            external_id=f"gcal:{ev.get('id', s_dt.isoformat())}",
                            title=title,
                            project_hint="",
                            activity_date=s_dt.date(),
                            started_at=s_dt,
                            ended_at=e_dt,
                            duration_minutes=mins,
                            url=str(ev.get("htmlLink") or ""),
                            metadata={
                                "kind": "calendar_event",
                                "response_status": response_status,
                                "calendar_name": conn.surge_calendar_name,
                                "location": ev_location,
                                "organizer": organizer_label,
                                "attendees_count": len(attendees),
                                "description": ev_desc,
                                "detail": ev_desc or f"Completed {mins}m event in {conn.surge_calendar_name or 'Surge'} calendar",
                            },
                        )
                    )
    except httpx.HTTPError as exc:
        warnings.append(f"Google Calendar fetch unreachable ({exc.__class__.__name__}).")

    return logs, warnings


HR_PORTAL_WORKFLOWS: dict[str, tuple[str, str]] = {
    "account_request.onboarding_submitted": ("HR-ONBOARDING", "HR: Employee Onboarding"),
    "account_request.deactivation_submitted": ("HR-OFFBOARDING", "HR: Employee Offboarding & Account Status"),
    "account_request.reactivation_submitted": ("HR-OFFBOARDING", "HR: Employee Offboarding & Account Status"),
    "account_request.cancelled": ("HR-OFFBOARDING", "HR: Employee Offboarding & Account Status"),
    "user.updated": ("HR-DIRECTORY", "HR: Employee Profile & Contract Updates"),
}

IT_PORTAL_WORKFLOWS: dict[str, tuple[str, str]] = {
    "user.created": ("IT-PROVISIONING", "IT: Account Provisioning & Onboarding"),
    "user.org_worktools_linked": ("IT-PROVISIONING", "IT: Account Provisioning & Onboarding"),
    "account_request.rejected": ("IT-PROVISIONING", "IT: Account Request Reviews"),
    "user.deactivated": ("IT-OFFBOARDING", "IT: Account Termination & Access Removal"),
    "user.activated": ("IT-OFFBOARDING", "IT: Account Reactivation"),
    "user.unlocked": ("IT-SECURITY", "IT: Account Security & Session Operations"),
    "user.sessions_force_revoked": ("IT-SECURITY", "IT: Account Security & Session Operations"),
    "integrations.org_connected": ("IT-WORKTOOLS", "IT: Company Worktools Administration"),
    "integrations.org_disconnected": ("IT-WORKTOOLS", "IT: Company Worktools Administration"),
    "integrations.org_tested": ("IT-WORKTOOLS", "IT: Company Worktools Administration"),
    "project.resource_access_granted": ("IT-ACCESS", "IT: Project Resource Access Provisioning"),
    "project.resource_access_revoked": ("IT-ACCESS", "IT: Project Resource Access Provisioning"),
    "project.resource_access_rejected": ("IT-ACCESS", "IT: Project Resource Access Provisioning"),
    "project.imported_from_jira": ("IT-PROJECTS", "IT: Jira Space & Repository Sync"),
    "project.synced_from_jira": ("IT-PROJECTS", "IT: Jira Space & Repository Sync"),
    "project.auto_synced_from_jira": ("IT-PROJECTS", "IT: Jira Space & Repository Sync"),
    "project.github_repo_linked": ("IT-PROJECTS", "IT: Jira Space & Repository Sync"),
}


def _fetch_internal_portal_logs(
    db: Session,
    *,
    user_id: str,
    user_full_name: str,
    department_name: str,
    is_hr: bool,
    is_it: bool,
    start_date: date,
    end_date: date,
) -> list[RawActivityLogDTO]:
    """
    Captures real in-product operational work performed by HR and IT staff
    (onboarding, terminations, profile/contract updates, worktool setup, access grants, etc.).
    Strictly scoped to actions executed by `user_id`.
    """
    workflows: dict[str, tuple[str, str]] = {}
    if is_hr:
        workflows.update(HR_PORTAL_WORKFLOWS)
    if is_it:
        workflows.update(IT_PORTAL_WORKFLOWS)
    if not workflows:
        return []

    start_dt = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(end_date, time.max, tzinfo=timezone.utc)
    records = identity_contract.list_user_work_audit_logs(
        db,
        actor_user_id=user_id,
        start_dt=start_dt,
        end_dt=end_dt,
        event_types=list(workflows.keys()),
    )

    logs: list[RawActivityLogDTO] = []
    for rec in records:
        task_key, workflow_title = workflows[rec.event_type]
        logs.append(
            RawActivityLogDTO(
                provider="surge_portal",
                external_id=f"portal:{rec.id}",
                title=rec.detail[:200],
                project_hint="",
                activity_date=rec.created_at.date(),
                started_at=rec.created_at,
                ended_at=None,
                duration_minutes=None,
                url="",
                metadata={
                    "issue_key": task_key,
                    "workflow_title": workflow_title,
                    "kind": rec.event_type,
                    "author": user_full_name,
                    "department": department_name,
                    "detail": rec.detail,
                    "target_user_id": rec.target_user_id or "",
                },
            )
        )
    return logs


def fetch_user_activity_logs(
    db: Session,
    *,
    user_id: str,
    start_date: date,
    end_date: date,
    allowed_jira_project_keys: list[str] | None = None,
    allowed_github_repos: list[str] | None = None,
) -> ActivityFetchResult:
    """
    Fetches permitted worktool activity logs for a single employee within [start_date, end_date].
    Honors every privacy flag in UserPrivacySetting before making any external call.
    """
    user = identity_contract.get_user_summary(db, user_id)
    if user is None or not user.is_active:
        return ActivityFetchResult(
            suggestions_enabled=False,
            enabled_sources=[],
            logs=[],
            warnings=["User account not found or inactive."],
        )

    privacy = identity_contract.get_privacy_flags(db, user_id)
    if not privacy.timesheet_suggestions_enabled:
        return ActivityFetchResult(
            suggestions_enabled=False,
            enabled_sources=[],
            logs=[],
            warnings=[],
        )

    enabled_sources: list[str] = []
    all_logs: list[RawActivityLogDTO] = []
    warnings: list[str] = []

    if privacy.jira_enabled and (user.jira_site_linked or bool(user.jira_account_id.strip())):
        enabled_sources.append("jira")
        j_logs, j_warn = _fetch_jira_logs(
            db,
            user_email=user.email,
            jira_account_id=user.jira_account_id,
            start_date=start_date,
            end_date=end_date,
            allowed_project_keys=allowed_jira_project_keys,
        )
        all_logs.extend(j_logs)
        warnings.extend(j_warn)

    if privacy.github_enabled and (user.github_org_linked or bool(user.github_username.strip())):
        enabled_sources.append("github")
        g_logs, g_warn = _fetch_github_logs(
            db,
            user_email=user.email,
            github_username=user.github_username,
            start_date=start_date,
            end_date=end_date,
            repo_full_names=allowed_github_repos or [],
        )
        all_logs.extend(g_logs)
        warnings.extend(g_warn)

    if privacy.calendar_enabled:
        user_cals = integrations_repo.list_user_calendars(db, user_id)
        for conn in user_cals:
            if conn.status != ConnectionStatus.CONNECTED.value:
                continue
            if conn.provider == WorktoolProvider.GOOGLE_CALENDAR.value:
                enabled_sources.append("google_calendar")
                gc_logs, gc_warn = _fetch_google_surge_calendar_logs(
                    db, conn=conn, start_date=start_date, end_date=end_date
                )
                all_logs.extend(gc_logs)
                warnings.extend(gc_warn)

    if user.is_hr or user.is_it:
        enabled_sources.append("surge_portal")
        portal_logs = _fetch_internal_portal_logs(
            db,
            user_id=user.id,
            user_full_name=user.full_name,
            department_name=user.department_name,
            is_hr=user.is_hr,
            is_it=user.is_it,
            start_date=start_date,
            end_date=end_date,
        )
        all_logs.extend(portal_logs)

    all_logs.sort(key=lambda item: item.started_at)
    return ActivityFetchResult(
        suggestions_enabled=True,
        enabled_sources=enabled_sources,
        logs=all_logs,
        warnings=warnings,
    )
