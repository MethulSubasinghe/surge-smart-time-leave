"""US14 the endpoint around the phrase reader; the phrases themselves are in test_leave_phrases.py."""

import pytest
from test_us05_us06_us11_leave_requests import DANIEL, NADIA, env  # noqa: F401 (env: fixture)

from app.core.database import Base
from app.modules.identity.repository import identity_repo
from app.modules.leave.models import LeaveHoliday
from app.modules.leave.repository import leave_repo

URL = "/api/leave/interpret"


def interpret(env, text, who=DANIEL):
    return env.client.post(URL, headers=env.h(who), json={"text": text})


def type_id(env, code):
    return leave_repo.get_type_by_code(env.db, code).id


def test_us14_the_answer_fills_the_request_form(env):
    resp = interpret(env, "Annual leave next Friday afternoon")  # today is Monday 14 December 2026
    assert resp.status_code == 200, resp.text
    form = resp.json()
    assert form == {"type_id": type_id(env, "annual"), "start_date": "2026-12-25", "end_date": "2026-12-25",
                    "part": "afternoon", "start_time": None, "end_time": None, "question": None}
    form.pop("question")
    env.db.query(LeaveHoliday).delete()  # 25 December
    env.db.commit()
    assert env.client.post("/api/leave/preview", headers=env.h(DANIEL), json=form).json()["total_hours"] == 4


def test_us14_a_question_keeps_what_was_understood(env):
    body = interpret(env, "off next Friday afternoon").json()
    assert body["type_id"] is None and body["start_date"] == "2026-12-25" and "type of leave" in body["question"]
    body = interpret(env, "sick from 2pm on 12 January").json()
    assert (body["part"], body["start_time"], body["end_time"]) == ("custom", "14:00:00", "17:00:00")


def test_us14_only_types_the_person_may_use(env):
    identity_repo.get_user_by_email(env.db, DANIEL).paid_leave_eligible = False
    leave_repo.get_type_by_code(env.db, "sick").is_active = False
    env.db.commit()
    body = interpret(env, "annual leave tomorrow").json()
    assert body["type_id"] is None and "cannot use that type" in body["question"] and body["start_date"]
    assert interpret(env, "unpaid leave tomorrow").json()["type_id"] == type_id(env, "unpaid")
    assert interpret(env, "annual leave tomorrow", NADIA).json()["type_id"] == type_id(env, "annual")
    assert interpret(env, "sick tomorrow", NADIA).json()["type_id"] is None


def test_us14_saves_nothing_and_logs_nothing(env, caplog):
    env.h(DANIEL)
    count = lambda: {t.name: env.db.query(t).count() for t in Base.metadata.sorted_tables}
    before = count()
    with caplog.at_level("DEBUG"):
        assert interpret(env, "sick tomorrow, my secretword surgery").status_code == 200
    assert count() == before and "secretword" not in caplog.text


@pytest.mark.parametrize("text", ["", "x" * 301])
def test_us14_text_is_1_to_300_characters(env, text):
    assert interpret(env, text).status_code == 422


def test_us14_needs_a_session(env):
    assert env.client.post(URL, json={"text": "annual leave tomorrow"}).status_code == 401
