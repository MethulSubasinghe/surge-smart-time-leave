"""US06: what the approver sees when the team or the calendar changes after a request was sent."""

from app.modules.leave.models import LeaveRequest, LeaveRequestDay, LeaveRequestStatus
from app.modules.leave.repository import leave_repo
from test_us05_us06_us11_leave_requests import (  # noqa: F401 (env: fixture)
    DANIEL, ELENA, MAYA, MON, SARAH, SECRET, WED, env,
)


def test_us06_approver_sees_a_teammates_leave_approved_after_the_request(env):
    env.join("TECH-NOVA", DANIEL)  # with Maya
    mine = env.request(DANIEL, "annual", MON, WED)
    other = env.request(MAYA, "sick", MON, part="morning")
    item = next(w for w in env.waiting(SARAH) if w["id"] == mine["id"])
    assert item["warnings"] == []  # the teammate's leave is only pending

    assert env.approve(SARAH, other).status_code == 200
    [item] = env.waiting(SARAH)
    assert item["warnings"] == [{"code": "teammates_absent", "message": "1 teammate has approved leave in this period."}]
    assert "Maya" not in str(item) and "Sick" not in str(item) and SECRET not in str(item["warnings"])
    assert env.approve(SARAH, item).status_code == 200  # a clash warns, it never blocks


def test_us06_approval_refuses_an_overlap_that_appeared_after_the_request(env):
    first, second = env.request(DANIEL, "annual", MON), env.request(DANIEL, "annual", WED)
    # The app refuses an overlapping request, so the clash is written straight to the database.
    env.db.query(LeaveRequestDay).filter_by(request_id=second["id"]).one().day = MON
    env.db.get(LeaveRequest, second["id"]).status = LeaveRequestStatus.APPROVED.value
    env.db.commit()

    resp = env.approve(SARAH, first)
    assert resp.status_code == 409 and "overlaps other leave" in resp.json()["detail"]
    assert env.db.get(LeaveRequest, first["id"]).status == LeaveRequestStatus.PENDING.value


def test_us06_the_only_leadership_member_is_told_why_nobody_can_approve(env):
    body = {"type_id": leave_repo.get_type_by_code(env.db, "annual").id, "start_date": str(MON), "end_date": str(MON)}
    resp = env.client.post("/api/leave/preview", headers=env.h(ELENA), json=body)
    assert resp.status_code == 409 and "no other active Leadership member" in resp.json()["detail"]
