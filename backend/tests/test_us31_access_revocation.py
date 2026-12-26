"""US31: access that is no longer needed raises a revoke, and only an approved revoke stops matching."""

import time as clock
from datetime import timedelta

import pytest
from test_integrations_webhooks import GH_SECRET, _gh, _push
from test_timesheet_suggestions import build
from test_timesheets import FRI, MON, THU, TUE, WED, at, lines_on, log, open_week
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    ALEX, DANIEL, ELENA, MAYA, NADIA, SARAH, _both, _deactivate, env, needs_postgres,
)

from app.core.config import get_settings
from app.core.dates import business_today
from app.core.events import DomainEvent, event_bus
from app.modules.identity.models import SecurityAuditLog, User
from app.modules.integrations.models import ActivityLog
from app.modules.notifications.models import Notification
from app.modules.projects.models import AccessRequest, ProjectMembership
from app.modules.projects.repository import project_repo
from app.modules.projects.service import _on_user_deactivated, project_service
from app.modules.timesheets.suggestions import EvidenceItem

KEVIN, BOSS = "kevin.rodrigo@surge.global", "it.manager@surge.global"
NOVA, SHARED, STAGING, JIRA = "surge-global-pppm/nova", "surge-global-pppm/shared-ui", "nova-staging", "NOVA"
YESTERDAY = business_today() - timedelta(days=1)


def nova(env):
    return project_repo.get_by_code(env.db, "TECH-NOVA")


def ask(env, ref=NOVA, who=MAYA):
    resource = next(r for r in project_repo.list_resources(env.db, project_id=nova(env).id) if r.ref == ref)
    return env.client.post(f"/api/projects/{nova(env).id}/access-requests", headers=env.h(ALEX),
                           json={"resource_id": resource.id, "target_user_id": env.uid(who), "reason": "Joining"})


def review(env, request_id, decision="approve", who=KEVIN, **body):
    return env.client.post(
        f"/api/access-requests/{request_id}/review", headers=env.h(who), json={"decision": decision, **body})


def grant(env, ref=NOVA, who=MAYA):
    asked = ask(env, ref, who)
    assert asked.status_code == 201, asked.text
    done = review(env, asked.json()["id"])
    assert done.status_code == 200, done.text
    return done.json()


def queue(env, status="pending", who=KEVIN):
    resp = env.client.get("/api/access-requests", headers=env.h(who), params={"status": status} if status else {})
    assert resp.status_code == 200, resp.text
    return resp.json()


def rows(env, **filters):
    env.db.expire_all()
    found = env.db.query(AccessRequest).filter_by(**filters).order_by(AccessRequest.created_at).all()
    env.db.commit()
    return found


def revokes(env, status="pending"):
    return rows(env, type="revoke", status=status)


def audits(env, event):
    env.db.expire_all()
    return env.db.query(SecurityAuditLog).filter_by(event_type=event).all()


def remove(env, who=MAYA):
    project = nova(env)
    membership = env.db.query(ProjectMembership).filter_by(project_id=project.id, user_id=env.uid(who), status="active").one()
    url = f"/api/projects/{project.id}/members/{membership.id}"
    resp = env.client.delete(url, headers=env.h(SARAH))
    assert resp.status_code == 200, resp.text
    return membership.id


def close(env):
    return env.client.post(f"/api/projects/{nova(env).id}/close", headers=env.h(SARAH), json={"reason": "Delivered"})


def change(env, model, row_id, **values):
    env.db.expire_all()
    row = env.db.get(model, row_id)
    for name, value in values.items():
        setattr(row, name, value)
    env.db.commit()


def expire(env, granted):
    change(env, AccessRequest, granted["id"], expires_at=YESTERDAY)


# ---------- The triggers, each one twice ----------


def test_us31_removing_a_member_raises_one_revoke_per_approved_resource(env):
    grant(env, NOVA), grant(env, STAGING)
    ask(env, JIRA)  # still pending when she leaves
    remove(env)
    assert [r.reason for r in revokes(env)] == ["member_removed"] * 2  # in the same request, before any queue opens

    first = queue(env)
    assert queue(env) == first and len(first) == 2  # opening twice adds nothing
    github = next(r for r in first if r["resource_ref"] == NOVA)
    assert (github["type"], github["status"], github["revoke_reason"]) == ("revoke", "pending", "member_removed")
    assert github["reason"] == "The person was removed from the project"
    assert (github["requested_by_user_id"], github["requested_by_name"]) == (None, "System")
    assert "yourself in GitHub" in github["manual_step"] and "changes nothing in the tool" in github["manual_step"]

    assert len(audits(env, "access_request.revoke_raised")) == 2
    notes = env.notes(KEVIN, "projects.revokes_raised")
    assert [(n["link"], "2 accesses on TECH-NOVA must be reviewed" in n["message"]) for n in notes] == [("access_requests", True)]


def test_us31_no_approved_grant_means_no_revoke(env):
    asked = ask(env).json()
    assert review(env, asked["id"], "reject", review_note="Not needed").status_code == 200
    remove(env)
    assert queue(env) == [] and revokes(env) == []


def test_us31_closing_a_project_raises_revokes_and_keeps_the_ones_already_waiting(env):
    env.join("TECH-NOVA", DANIEL)
    grant(env), grant(env, STAGING, DANIEL)
    remove(env)
    assert close(env).status_code == 200
    assert close(env).status_code == 409
    queue(env), queue(env)
    assert sorted(r.reason for r in revokes(env)) == ["member_removed", "project_closed"]
    assert review(env, revokes(env)[0].id).status_code == 200  # a closed project does not block the revoke


def test_us31_deactivation_event_raises_revokes_and_repeating_it_does_nothing(env):
    grant(env)
    _deactivate(env, MAYA)
    assert [r.reason for r in revokes(env)] == ["account_deactivated"]
    event_bus.publish(DomainEvent("identity.user_deactivated", db=env.db, payload={
        "user_id": env.uid(MAYA), "department_code": "technology"}))
    assert [r["revoke_reason"] for r in queue(env)] == ["account_deactivated"]
    assert audits(env, "access_request.revoke_raised")[0].actor_user_id is None  # the system, not the IT reviewer
    assert event_bus._handlers["identity.user_deactivated"].count(_on_user_deactivated) == 1


def test_us31_lost_deactivation_event_is_repaired_by_opening_the_queue(env):
    grant(env)
    pending = ask(env, STAGING).json()
    event_bus.unsubscribe("identity.user_deactivated", _on_user_deactivated)
    try:
        _deactivate(env, MAYA)
    finally:
        event_bus.subscribe("identity.user_deactivated", _on_user_deactivated)
    assert revokes(env) == []
    late = review(env, pending["id"])  # the grant is still pending, but can no longer be approved
    assert late.status_code == 409 and "account was deactivated" in late.json()["detail"]
    assert [r["revoke_reason"] for r in queue(env)] == ["account_deactivated"]
    assert rows(env, id=pending["id"])[0].status == "cancelled"


@pytest.mark.parametrize("cause", ["contract_ended", "access_expired"])
def test_us31_contract_end_and_expired_access_are_added_when_the_queue_opens(env, cause):
    granted = grant(env)
    change(env, User, env.uid(MAYA), contract_end_date=business_today())
    change(env, AccessRequest, granted["id"], expires_at=business_today())
    assert queue(env) == []  # the last day still counts
    if cause == "contract_ended":
        change(env, User, env.uid(MAYA), contract_end_date=YESTERDAY)
        assert ask(env, STAGING).status_code == 400
    expire(env, granted)
    assert [r["revoke_reason"] for r in queue(env)] == [r["revoke_reason"] for r in queue(env)] == [cause]


def test_us31_raising_revokes_is_nobodys_work_evidence(env):
    grant(env)
    before = env.db.query(ActivityLog).filter_by(user_id=env.uid(SARAH)).count()
    remove(env)
    after = env.db.query(ActivityLog).filter_by(user_id=env.uid(SARAH)).count()
    assert after - before == 1  # "Project member removed", and nothing for the revoke


# ---------- Pending grants ----------


def test_us31_pending_grant_of_someone_who_left_cannot_become_access(env):
    pending = ask(env).json()
    remove(env)
    assert rows(env, id=pending["id"])[0].status == "cancelled"
    refused = review(env, pending["id"])
    assert refused.status_code == 409 and "removed from the project" in refused.json()["detail"]
    assert ask(env).status_code == 400  # not on the day of the removal either
    assert [a.target_user_id for a in audits(env, "access_request.cancelled")] == [env.uid(MAYA)]


# ---------- IT's decision ----------


def test_us31_only_it_decides_and_a_revoke_cannot_be_rejected(env):
    grant(env)
    remove(env)
    (revoke,) = revokes(env)
    for who in (ALEX, SARAH, NADIA, ELENA):
        assert review(env, revoke.id, who=who).status_code == 403
    refused = review(env, revoke.id, "reject", review_note="Keep it")
    assert refused.status_code == 409 and "cannot be rejected" in refused.json()["detail"]
    assert revokes(env)[0].id == revoke.id

    done = review(env, revoke.id, review_note="Removed in GitHub")
    assert (done.status_code, done.json()["status"], done.json()["account_linked"]) == (200, "approved", True)
    assert review(env, revoke.id).status_code == 409
    assert queue(env) == []  # it is not raised again
    row = audits(env, "access_request.approved")[-1]
    assert (row.metadata_json["type"], row.target_user_id) == ("revoke", env.uid(MAYA))
    # The project manager is not told that "IT approved your access request".
    assert env.db.query(Notification).filter_by(ref_id=revoke.id, event="projects.access_granted").count() == 0


def test_us31_people_who_left_and_retired_resources_do_not_block_a_revoke(env):
    granted = grant(env)
    retired = env.client.post(
        f"/api/projects/{nova(env).id}/resources/{granted['resource_id']}/retire", headers=env.h(ALEX))
    assert retired.status_code == 200
    _deactivate(env, MAYA)
    (revoke,) = queue(env)
    assert review(env, revoke["id"]).status_code == 200


def test_us31_nobody_decides_about_their_own_access(env):
    expire(env, grant(env))
    (revoke,) = queue(env)
    change(env, AccessRequest, revoke["id"], target_user_id=env.uid(KEVIN))
    own = review(env, revoke["id"])
    assert own.status_code == 403 and "about you" in own.json()["detail"]
    assert audits(env, "rbac.denied")[-1].metadata_json["access_request_id"] == revoke["id"]


def test_us31_nobody_decides_a_grant_they_asked_for(env):
    asked = ask(env).json()
    # A project manager who moved to IT after asking.
    change(env, AccessRequest, asked["id"], requested_by_user_id=env.uid(KEVIN))
    for decision in ("approve", "reject"):
        own = review(env, asked["id"], decision, review_note="Mine")
        assert own.status_code == 403 and "you made" in own.json()["detail"]
    assert audits(env, "rbac.denied")[-1].metadata_json["access_request_id"] == asked["id"]
    assert review(env, asked["id"], who=BOSS).status_code == 200


def test_us31_access_another_project_still_needs_must_not_be_removed(env):
    grant(env, SHARED), grant(env)
    remove(env)
    steps = {r["resource_ref"]: r["manual_step"] for r in queue(env)}
    assert steps[SHARED].startswith("Do not remove this access in GitHub")
    assert "TECH-ORBIT" in steps[SHARED] and "only records the end for TECH-NOVA" in steps[SHARED]
    assert steps[NOVA].startswith("Remove this access yourself in GitHub")
    url = f"/api/projects/{nova(env).id}/access-requests"
    assert {r["manual_step"] for r in env.client.get(url, headers=env.h(ALEX)).json()} == {None}  # only for IT

    orbit = project_repo.get_by_code(env.db, "TECH-ORBIT").id
    there = env.db.query(ProjectMembership).filter_by(project_id=orbit, user_id=env.uid(MAYA)).one().id
    change(env, ProjectMembership, there, status="ended", end_date=YESTERDAY)
    revoke = next(r for r in queue(env) if r["resource_ref"] == SHARED)
    assert revoke["manual_step"].startswith("Remove this access yourself")
    done = review(env, revoke["id"]).json()
    assert done["status"] == "approved" and done["manual_step"] is None


def test_us31_other_project_that_already_ended_the_access_does_not_count(env):
    shared = grant(env, SHARED)
    orbit = project_repo.get_by_code(env.db, "TECH-ORBIT").id
    resource = project_repo.find_resource(env.db, project_id=orbit, kind="github_repo", ref=SHARED).id
    env.db.add(AccessRequest(
        type="revoke", status="approved", project_id=orbit, resource_id=resource, target_user_id=env.uid(MAYA),
        requested_by_user_id=env.uid(ALEX), reason="access_expired", reviewed_at=at(MON, "09:00")))
    env.db.commit()
    expire(env, shared)
    assert queue(env)[0]["manual_step"].startswith("Remove this access yourself")


# ---------- Needed again ----------


def test_us31_adding_the_person_back_cancels_the_waiting_revoke(env):
    grant(env)
    membership = remove(env)
    (revoke,) = revokes(env)
    change(env, ProjectMembership, membership, end_date=YESTERDAY)
    back = env.client.post(f"/api/projects/{nova(env).id}/members", headers=env.h(SARAH), json={"user_id": env.uid(MAYA)})
    assert back.status_code == 201, back.text
    assert rows(env, id=revoke.id)[0].status == "cancelled" and queue(env) == []
    stale = review(env, revoke.id)
    assert stale.status_code == 409 and "needed again" in stale.json()["detail"]
    assert ask(env).status_code == 409  # the first grant never ended

    remove(env)  # and leaving once more raises a new one
    assert len(revokes(env)) == 1


def test_us31_someone_removed_by_mistake_can_be_added_back_the_same_day(env):
    grant(env)
    membership = remove(env)
    (revoke,) = revokes(env)
    url, body = f"/api/projects/{nova(env).id}/members", {"user_id": env.uid(MAYA)}
    assert env.client.post(url, headers=env.h(SARAH), json=body).status_code == 201
    env.db.expire_all()
    (row,) = env.db.query(ProjectMembership).filter_by(project_id=nova(env).id, user_id=env.uid(MAYA))
    assert (row.id, row.status, row.end_date) == (membership, "active", None)  # one row, so one project today
    assert rows(env, id=revoke.id)[0].status == "cancelled" and queue(env) == []
    assert env.client.post(url, headers=env.h(SARAH), json=body).status_code == 409
    assert audits(env, "project.member_added")[-1].metadata_json["reopened"] is True


def test_us31_reason_that_disappeared_stops_the_approval_and_the_queue_cancels_it(env):
    grant(env)
    change(env, User, env.uid(MAYA), contract_end_date=YESTERDAY)
    (revoke,) = queue(env)
    change(env, User, env.uid(MAYA), contract_end_date=None)
    assert review(env, revoke["id"]).status_code == 409
    assert queue(env) == [] and rows(env, id=revoke["id"])[0].status == "cancelled"


def test_us31_new_grant_approved_first_cancels_the_revoke_of_the_expired_one(env):
    expire(env, grant(env))
    (revoke,) = queue(env)
    grant(env)
    assert rows(env, id=revoke["id"])[0].status == "cancelled"
    assert queue(env) == []


def test_us31_access_can_be_granted_again_after_a_revoke(env):
    expire(env, grant(env))
    assert review(env, queue(env)[0]["id"]).status_code == 200
    grant(env)
    assert ask(env).status_code == 409  # the new grant counts, the old one does not
    assert queue(env) == []
    remove(env)
    assert len(revokes(env)) == 1


def test_us31_revokes_raised_by_an_approval_or_by_adding_a_member_tell_it(env):
    expired = grant(env)
    asked = ask(env, STAGING).json()
    expire(env, expired)
    assert review(env, asked["id"]).status_code == 200
    assert [r.id for r in revokes(env)] == [n["ref_id"] for n in env.notes(KEVIN, "projects.revokes_raised")]

    assert review(env, revokes(env)[0].id).status_code == 200
    (old,) = [r for r in rows(env, type="grant", status="approved") if r.id == asked["id"]]
    expire(env, {"id": old.id})
    # Left before revokes existed, so nothing is waiting when she comes back.
    membership = env.db.query(ProjectMembership).filter_by(
        project_id=nova(env).id, user_id=env.uid(MAYA), status="active").one().id
    change(env, ProjectMembership, membership, status="ended", end_date=YESTERDAY)
    back = env.client.post(f"/api/projects/{nova(env).id}/members", headers=env.h(SARAH), json={"user_id": env.uid(MAYA)})
    assert back.status_code == 201, back.text
    (raised,) = revokes(env)
    assert raised.id in [n["ref_id"] for n in env.notes(KEVIN, "projects.revokes_raised")]


# ---------- Effect on matching ----------


@pytest.fixture()
def commit(env, monkeypatch):
    monkeypatch.setattr(get_settings(), "github_webhook_secret", GH_SECRET)

    def send(day, hhmm, repo=NOVA):
        sha = f"sha-{repo}-{day}-{hhmm}"
        body = _push(repo, {"id": sha, "timestamp": at(day, hhmm).isoformat(), "message": "Work",
                            "author": {"name": "Maya", "username": "demo-maya"}})
        assert _gh(env.client, "push", body, sha).status_code == 200
        row = env.db.query(ActivityLog).filter_by(external_event_id=f"{repo}:{sha}").one()
        return row.match_status, row.project_id

    return send


def revoke_at(env, moment, ref=NOVA):
    """Granted on Monday 09:00, revoked at this moment."""
    granted = grant(env, ref)
    expire(env, granted)
    (revoke,) = queue(env)
    assert review(env, revoke["id"]).status_code == 200
    change(env, AccessRequest, granted["id"], reviewed_at=at(MON, "09:00"))
    change(env, AccessRequest, revoke["id"], reviewed_at=moment)


def test_us31_activity_follows_its_own_time_and_not_its_arrival(env, commit):
    project = nova(env).id
    revoke_at(env, at(WED, "12:00"))
    again = grant(env)
    change(env, AccessRequest, again["id"], reviewed_at=at(THU, "09:00"))
    # All of these arrive after every decision.
    assert commit(TUE, "10:00") == commit(WED, "11:59") == commit(WED, "12:00") == ("matched", project)
    assert commit(WED, "12:01") == commit(THU, "08:59") == ("needs_project", None)
    assert commit(THU, "09:01") == ("matched", project)


def test_us31_only_an_approved_revoke_stops_matching(env, commit):
    matched = ("matched", nova(env).id)
    assert commit(TUE, "10:00") == matched  # she never had a request
    expire(env, grant(env))
    assert len(queue(env)) == 1
    change(env, AccessRequest, revokes(env)[0].id, created_at=at(MON, "09:00"))
    assert commit(WED, "10:00") == matched  # expired and waiting for IT


def test_us31_a_revoke_is_for_one_project_and_one_person(env, commit):
    orbit = project_repo.get_by_code(env.db, "TECH-ORBIT").id
    assert commit(TUE, "10:00", SHARED) == ("ambiguous", None)
    revoke_at(env, at(TUE, "12:00"), SHARED)
    assert commit(TUE, "13:00", SHARED) == ("matched", orbit)
    assert commit(TUE, "13:00") == ("matched", nova(env).id)  # her other Nova repository


def test_us31_later_activity_cannot_be_placed_by_hand(env, commit):
    project = nova(env).id
    revoke_at(env, at(WED, "12:00"))
    commit(WED, "11:00"), commit(WED, "13:00")
    before, after = env.db.query(ActivityLog).filter(ActivityLog.resource_ref == NOVA).order_by(ActivityLog.occurred_at)
    ids = [before.id, after.id]
    env.db.commit()
    place = lambda i, **body: env.client.post(
        f"/api/integrations/evidence/{i}/assign", headers=env.h(MAYA), json=body)
    refused = place(ids[1], project_id=project)
    assert refused.status_code == 403 and "had ended before this activity" in refused.json()["detail"]
    assert audits(env, "rbac.denied")[-1].metadata_json == {"activity_id": ids[1], "project_id": project}
    assert audits(env, "evidence.assigned") == []

    assert place(ids[1], internal=True).status_code == 200  # her work still counts, only not there
    assert place(ids[0], dismiss=True).status_code == 200
    assert place(ids[0], project_id=project).json()["match_status"] == "matched"
    row = audits(env, "evidence.assigned")[-1]
    assert (row.actor_user_id, row.metadata_json) == (env.uid(MAYA), {
        "activity_id": ids[0], "source": "github", "project_id": project, "status": "matched",
        "old_project_id": None, "old_status": "dismissed"})
    assert "Work" not in row.detail  # the commit message

    resource = project_repo.find_resource(env.db, project_id=project, kind="github_repo", ref=NOVA).id
    env.client.post(f"/api/projects/{project}/resources/{resource}/retire", headers=env.h(ALEX)).raise_for_status()
    assert place(ids[1], project_id=project).status_code == 403  # retiring the repository opens no way round


def _open_issue_on_wednesday(env):
    env.db.add(log(env.uid(MAYA), nova(env).id, "issue_transition", WED, "09:30", key="NOVA-7", status_to="In Progress"))
    env.db.commit()
    sheet = open_week(env.client, env.h(MAYA))
    assert all(lines_on(sheet, day) for day in (WED, THU, FRI))  # never closed, so it fills the week
    return lines_on(sheet, WED)[0]


def test_us31_suggestions_from_an_open_issue_end_when_the_access_ends(env):
    _open_issue_on_wednesday(env)
    revoke_at(env, at(WED, "12:00"), JIRA)
    sheet = open_week(env.client, env.h(MAYA))
    assert [ln["hours"] for ln in lines_on(sheet, WED)] == [2.5]
    assert lines_on(sheet, THU) == lines_on(sheet, FRI) == []


def test_us31_a_confirmed_line_never_changes(env):
    line = _open_issue_on_wednesday(env)
    resp = env.client.patch(f"/api/timesheets/lines/{line['id']}", headers=env.h(MAYA), json={"status": "confirmed"})
    assert resp.status_code == 200, resp.text
    revoke_at(env, at(WED, "12:00"), JIRA)
    (kept,) = lines_on(open_week(env.client, env.h(MAYA)), WED)
    assert (kept["id"], kept["status"], kept["hours"]) == (line["id"], "confirmed", line["hours"])


def test_us31_window_that_closed_before_the_revoke_keeps_its_end():
    opened = EvidenceItem("a", "issue_transition", "p", at(WED, "09:00"), ref="N-1", status_to="In Progress",
                          access_until=at(WED, "12:00"))
    done = EvidenceItem("b", "issue_transition", "p", at(WED, "10:00"), ref="N-1", status_from="In Progress", status_to="Done")
    assert [float(ln.hours) for ln in build([opened, done])[WED].lines] == [1.0]


# ---------- Real row locks: PostgreSQL only ----------


def slow_changes(monkeypatch):
    """Hold each caller between reading the requests and writing, so without the lock both would add a revoke."""
    changes = project_service._access_changes
    monkeypatch.setattr(project_service, "_access_changes", lambda *a, **k: (changes(*a, **k), clock.sleep(1))[0])


@needs_postgres
def test_us31_two_it_staff_opening_the_queue_at_once_raise_one_revoke(env, monkeypatch):
    expire(env, grant(env))
    headers = [env.h(KEVIN), env.h(BOSS)]
    env.db.commit()
    slow_changes(monkeypatch)
    opened = lambda c, n: len(c.get("/api/access-requests?status=pending", headers=headers[n]).json())
    assert _both(env, opened) == [1, 1]
    assert len(revokes(env)) == len(audits(env, "access_request.revoke_raised")) == 1


@needs_postgres
def test_us31_grant_approved_while_the_person_is_removed_never_stays_without_a_revoke(env, monkeypatch):
    pending = ask(env).json()
    project, person = nova(env).id, env.uid(MAYA)
    membership = env.db.query(ProjectMembership).filter_by(project_id=project, user_id=person).one().id
    kevin, sarah = env.h(KEVIN), env.h(SARAH)
    env.db.commit()
    slow_changes(monkeypatch)

    def act(c, n):
        if n:
            return c.delete(f"/api/projects/{project}/members/{membership}", headers=sarah).status_code
        return c.post(f"/api/access-requests/{pending['id']}/review", headers=kevin, json={"decision": "approve"}).status_code

    codes = _both(env, act)
    status = rows(env, id=pending["id"])[0].status
    # Whoever was first: either the grant was cancelled, or it was approved and has its revoke.
    assert (codes, status, len(revokes(env))) in [([200, 409], "cancelled", 0), ([200, 200], "approved", 1)]
