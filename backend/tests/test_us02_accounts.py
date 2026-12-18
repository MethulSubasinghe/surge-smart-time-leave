import pytest
from conftest import _auth, _login

TEMP_PASSWORD = "SurgeValid#2026"


def _hr(client):
    return _auth(_login(client, "hr.manager@surge.global")["access_token"])


def _it(client, email="kevin.rodrigo@surge.global"):
    return _auth(_login(client, email)["access_token"])


def _onboard(client, hr_hdrs, email, **extra):
    return client.post(
        "/api/account-requests/onboarding",
        headers=hr_hdrs,
        json={
            "email": email,
            "full_name": "Ishan Menon",
            "role": "employee",
            "department_code": "technology",
            "employment_type": "intern",
            "contract_start_date": "2027-01-04",
            "contract_end_date": "2027-06-30",
            "reason": "Q1 intern cohort",
            **extra,
        },
    )


def _zara_request_id(client, hdrs):
    reqs = client.get("/api/account-requests?status=pending", headers=hdrs).json()
    return next(r["id"] for r in reqs if r["payload_json"]["email"] == "zara.menon@surge.global")


def test_us02_01_hr_entry_creates_pending_request_not_an_account(test_env):
    client, _ = test_env
    resp = _onboard(client, _hr(client), "ishan.menon@surge.global")

    assert resp.status_code == 201, resp.text
    assert resp.json()["status"] == "pending"
    assert resp.json()["target_user_id"] is None
    login = client.post("/api/auth/login", json={"email": "ishan.menon@surge.global", "password": TEMP_PASSWORD})
    assert login.status_code == 401


def test_us02_02_it_approval_creates_account_with_who_and_when(test_env):
    client, _ = test_env
    it_hdrs = _it(client)
    req_id = _zara_request_id(client, it_hdrs)

    approved = client.post(
        f"/api/account-requests/{req_id}/review",
        headers=it_hdrs,
        json={"decision": "approve", "initial_password": TEMP_PASSWORD},
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["status"] == "approved"
    assert body["requested_by_name"] == "Nadia Perera"
    assert body["reviewed_by_name"] == "Kevin Rodrigo"
    assert body["created_at"] and body["reviewed_at"]
    assert _login(client, "zara.menon@surge.global", TEMP_PASSWORD)["user"]["full_name"] == "Zara Menon"


def test_us02_03_it_rejects_only_with_reason_and_hr_sees_it(test_env):
    client, _ = test_env
    hr_hdrs = _hr(client)
    it_hdrs = _it(client)
    req_id = _onboard(client, hr_hdrs, "ishan.menon@surge.global").json()["id"]

    no_reason = client.post(f"/api/account-requests/{req_id}/review", headers=it_hdrs, json={"decision": "reject"})
    assert no_reason.status_code == 400
    rejected = client.post(
        f"/api/account-requests/{req_id}/review",
        headers=it_hdrs,
        json={"decision": "reject", "review_note": "Contract not signed yet"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    hr_view = next(r for r in client.get("/api/account-requests", headers=hr_hdrs).json() if r["id"] == req_id)
    assert hr_view["review_note"] == "Contract not signed yet"
    assert hr_view["target_user_id"] is None


def test_us02_04_hr_cannot_create_account_directly(test_env):
    client, _ = test_env
    resp = client.post(
        "/api/users",
        headers=_hr(client),
        json={
            "email": "direct.hr@surge.global",
            "full_name": "Direct Create",
            "password": TEMP_PASSWORD,
            "role": "employee",
            "department_code": "technology",
        },
    )
    assert resp.status_code == 403


def test_us02_05_it_cannot_invent_employee_details(test_env):
    client, _ = test_env
    it_hdrs = _it(client)
    direct = client.post(
        "/api/users",
        headers=it_hdrs,
        json={
            "email": "invented.it@surge.global",
            "full_name": "Invented Person",
            "password": TEMP_PASSWORD,
            "role": "employee",
            "department_code": "technology",
        },
    )
    assert direct.status_code == 403
    assert _onboard(client, it_hdrs, "invented.it@surge.global").status_code == 403


def test_us02_06_missing_email_is_refused(test_env):
    client, _ = test_env
    resp = client.post(
        "/api/account-requests/onboarding",
        headers=_hr(client),
        json={"full_name": "No Email", "role": "employee", "department_code": "technology", "reason": "Missing email"},
    )
    assert resp.status_code == 422


@pytest.mark.xfail(
    reason="US02-06 bug: onboarding accepts a contract end date before the start date "
    "(no check in identity/service.py submit_onboarding_request or OnboardingRequestCreate)",
    strict=True,
)
def test_us02_06_contract_end_before_start_is_refused(test_env):
    client, _ = test_env
    resp = _onboard(
        client, _hr(client), "ishan.menon@surge.global", contract_start_date="2027-06-01", contract_end_date="2027-01-01"
    )
    assert resp.status_code in (400, 422)


def test_us02_07_duplicate_email_is_refused(test_env):
    client, _ = test_env
    hr_hdrs = _hr(client)
    before = len(client.get("/api/account-requests", headers=hr_hdrs).json())

    assert _onboard(client, hr_hdrs, "maya.fernando@surge.global").status_code == 409
    assert _onboard(client, hr_hdrs, "zara.menon@surge.global").status_code == 409
    assert len(client.get("/api/account-requests", headers=hr_hdrs).json()) == before


def test_us02_08_second_approval_gets_already_decided_not_server_error(test_env):
    client, _ = test_env
    kevin = _it(client)
    marcus = _it(client, "it.manager@surge.global")
    req_id = _zara_request_id(client, kevin)
    approve = {"decision": "approve", "initial_password": TEMP_PASSWORD}

    assert client.post(f"/api/account-requests/{req_id}/review", headers=kevin, json=approve).status_code == 200
    second = client.post(f"/api/account-requests/{req_id}/review", headers=marcus, json=approve)
    assert second.status_code == 409
    assert "already" in second.json()["detail"].lower()


def test_us02_09_terminated_user_cannot_sign_in_and_history_is_kept(test_env):
    client, _ = test_env
    hr_hdrs = _hr(client)
    it_hdrs = _it(client)
    onboard_id = _zara_request_id(client, it_hdrs)
    zara_id = client.post(
        f"/api/account-requests/{onboard_id}/review",
        headers=it_hdrs,
        json={"decision": "approve", "initial_password": TEMP_PASSWORD},
    ).json()["target_user_id"]

    term = client.post(
        "/api/account-requests/lifecycle",
        headers=hr_hdrs,
        json={"target_user_id": zara_id, "request_type": "deactivation", "reason": "Internship ended early"},
    )
    assert term.status_code == 201, term.text
    assert client.post(f"/api/account-requests/{term.json()['id']}/review", headers=it_hdrs, json={"decision": "approve"}).status_code == 200

    login = client.post("/api/auth/login", json={"email": "zara.menon@surge.global", "password": TEMP_PASSWORD})
    assert login.status_code == 403
    history = {r["id"]: r["status"] for r in client.get("/api/account-requests", headers=hr_hdrs).json()}
    assert history[onboard_id] == "approved"
    assert history[term.json()["id"]] == "approved"
    zara = client.get("/api/users?search=zara.menon", headers=hr_hdrs).json()
    assert len(zara) == 1 and zara[0]["is_active"] is False
