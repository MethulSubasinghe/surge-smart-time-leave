"""
Backup demo replay (US32, sprint-1-flow-concept.md 8.2).

    python -m app.demo.replay [--week-start YYYY-MM-DD] [--base-url URL]

Posts the fixtures in ./fixtures to the real endpoints, so they go through the same signature
check, idempotency and matching as live deliveries:
- <source>.<event>.json: a list of GitHub / Jira payloads, signed with the configured secrets.
  Delivery ids are demo-<week start>-<file>-<index>: a second run for the same week is ignored.
- <persona>.ics: imported through the calendar endpoint after logging in as <persona>@surge.global.

Fixture tokens, resolved per Saturday-Friday week (Asia/Colombo), dN = N days after Saturday:
  "@at d3 10:15" ISO time | "@ms d3 10:15" epoch ms | "@sha label" demo-<40 hex> id | "@num label" int id |
  "@github maya.fernando" / "@jira maya.fernando" tool account from app.seed.DEMO_TOOL_ACCOUNTS |
  {d3 14:00} inside .ics files -> 20261215T140000
"""

import argparse
import hashlib
import hmac
import json
import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path

import httpx

from app.core.config import get_settings
from app.core.dates import BUSINESS_TZ, business_today
from app.seed import DEMO_TOOL_ACCOUNTS

FIXTURES = Path(__file__).parent / "fixtures"
_TOKEN = re.compile(r"@(at|ms|sha|num|github|jira) (.+)")
_ICS_TIME = re.compile(r"\{d([0-6]) (\d\d):(\d\d)\}")


def current_week_start(today: date | None = None) -> date:
    """Saturday on or before today (Colombo)."""
    today = today or business_today()
    return today - timedelta(days=(today.weekday() - 5) % 7)


def _local(week_start: date, spec: str) -> datetime:
    m = re.fullmatch(r"d([0-6]) (\d\d):(\d\d)", spec)
    if m is None:
        raise ValueError(f"Bad fixture time {spec!r}; expected 'dN HH:MM'.")
    return datetime.combine(week_start + timedelta(days=int(m[1])), time(int(m[2]), int(m[3])), tzinfo=BUSINESS_TZ)


def _resolve(value, week_start: date):
    if isinstance(value, dict):
        return {k: _resolve(v, week_start) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(v, week_start) for v in value]
    m = _TOKEN.fullmatch(value) if isinstance(value, str) else None
    if m is None:
        return value
    kind, arg = m.groups()
    if kind == "at":
        return _local(week_start, arg).isoformat()
    if kind == "ms":
        return int(_local(week_start, arg).timestamp() * 1000)
    if kind in ("github", "jira"):
        return DEMO_TOOL_ACCOUNTS[f"{arg}@surge.global"][kind]
    # Ids include the week, so replaying another week stores new events instead of hitting dedupe.
    # "@sha" ids (commit ids, Jira changelog ids) start with "demo-", so replayed rows are recognisable by
    # external_event_id; "@num" must stay a bare int (PR number, review id), so those rows are not.
    digest = hashlib.sha1(f"{week_start}:{arg}".encode()).hexdigest()
    return f"demo-{digest}" if kind == "sha" else int(digest[:7], 16)


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _check(resp: httpx.Response, what: str) -> httpx.Response:
    if resp.status_code >= 300:
        raise SystemExit(f"Replay stopped at {what}: HTTP {resp.status_code} {resp.text[:200]}")
    return resp


def run(client: httpx.Client, week_start: date, *, github_secret: str, jira_secret: str) -> dict[str, int]:
    """Replays every fixture through `client` (relative URLs); returns outcome counts."""
    if not github_secret or not jira_secret:
        raise SystemExit(
            "Set GITHUB_WEBHOOK_SECRET and JIRA_WEBHOOK_SECRET (the same values as the server) "
            "in backend/.env before replaying: deliveries are signed with them."
        )
    if week_start.weekday() != 5:
        raise SystemExit(f"--week-start must be a Saturday (weeks run Saturday to Friday); {week_start} is not.")

    summary: Counter[str] = Counter()
    for path in sorted(FIXTURES.glob("*.json")):
        source, event = path.stem.split(".")[:2]
        for i, payload in enumerate(json.loads(path.read_text())):
            body = json.dumps(_resolve(payload, week_start)).encode()  # sign exactly the bytes sent
            delivery = f"demo-{week_start}-{path.stem}-{i}"
            if source == "github":
                url = "/api/integrations/github"
                headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery, "X-Hub-Signature-256": _sign(github_secret, body)}
            else:
                url = "/api/integrations/jira"
                headers = {"X-Atlassian-Webhook-Identifier": delivery, "X-Hub-Signature": _sign(jira_secret, body)}
            resp = _check(client.post(url, content=body, headers={**headers, "Content-Type": "application/json"}), delivery)
            summary[f"{source} {resp.json()['status']}"] += 1

    for path in sorted(FIXTURES.glob("*.ics")):
        email = f"{path.stem}@surge.global"
        login = _check(
            client.post("/api/auth/login", json={"email": email, "password": get_settings().demo_seed_password}), f"login as {email}"
        )
        text = _ICS_TIME.sub(
            lambda m: f"{(week_start + timedelta(days=int(m[1]))):%Y%m%d}T{m[2]}{m[3]}00", path.read_text()
        )
        # Per week, like the ids above: the same UID next week would be this meeting, moved.
        text = re.sub(r"(?m)^UID:.+$", lambda m: f"{m[0]}-{week_start}", text)
        data = "\r\n".join(text.splitlines()).encode() + b"\r\n"  # RFC 5545 line endings
        resp = _check(
            client.post(
                "/api/integrations/calendar/import",
                files={"file": (path.name, data, "text/calendar")},
                headers={"Authorization": f"Bearer {login.json()['access_token']}"},
            ),
            f"calendar import for {email}",
        )
        summary.update({f"calendar {k}": v for k, v in resp.json().items() if v})
    return dict(summary)


def main(argv: list[str] | None = None) -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="python -m app.demo.replay", description="Replay the signed demo deliveries.")
    parser.add_argument("--week-start", type=date.fromisoformat, help="Saturday of the week (default: current week, Asia/Colombo)")
    parser.add_argument("--base-url", default=settings.demo_replay_base_url, help="Backend URL (default: DEMO_REPLAY_BASE_URL)")
    args = parser.parse_args(argv)
    with httpx.Client(base_url=args.base_url, timeout=30) as client:
        summary = run(
            client,
            args.week_start or current_week_start(),
            github_secret=settings.github_webhook_secret,
            jira_secret=settings.jira_webhook_secret,
        )
    for key, count in sorted(summary.items()):
        print(f"{key}: {count}")


if __name__ == "__main__":
    main()
