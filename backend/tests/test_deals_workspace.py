"""Deal workspace (v2): deals list and creation, profile with history, archive, deal team, people, notes, tasks
and information requests, the activity timeline, role policy, tenant isolation and append-only enforcement."""
from datetime import date, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import TestingSessionLocal
from tests.test_ci_api import team  # noqa: F401  (fixture)

B = "/api/v2"


def _create(client, h, **kw):
    body = {"company_name": "Synthetic Oat Co", "sector": "Food & beverage", "business_model": "d2c_brand",
            "currency": "inr", "round_name": "Seed", "round_size": "50000000", "pre_money_valuation": "250000000",
            "stage": "screening"} | kw
    r = client.post(f"{B}/deals", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _user_id(client, h):
    return client.get("/api/v1/auth/me", headers=h).json()["id"]


def test_create_list_and_filter_deals(client, team):  # noqa: F811
    H, _ = team
    a = _create(client, H["Analyst"])
    assert a["company_name"] == "Synthetic Oat Co" and a["stage"] == "screening" and a["currency"] == "INR"
    assert a["round_size"] == "50000000" and a["business_model"] == "d2c_brand" and a["version_no"] >= 2
    _create(client, H["Partner"], company_name="Synthetic Pet Labs", sector="Pet care", business_model="subscription",
            stage="diligence")
    got = client.get(f"{B}/deals", headers=H["Viewer"]).json()
    assert got["count"] == 2 and got["by_stage"] == {"screening": 1, "diligence": 1}
    assert [d["company_name"] for d in client.get(f"{B}/deals?stage=diligence", headers=H["Viewer"]).json()["items"]] \
        == ["Synthetic Pet Labs"]
    assert client.get(f"{B}/deals?q=oat", headers=H["Viewer"]).json()["count"] == 1
    assert client.get(f"{B}/deals?business_model=subscription", headers=H["Viewer"]).json()["count"] == 1
    assert client.get(f"{B}/deals", headers=H["Outsider"]).json()["count"] == 0      # other tenant sees nothing
    # the creator leads the deal team; the legacy decision status follows the stage
    teamv = client.get(f"{B}/decisions/{a['decision_id']}/team", headers=H["Viewer"]).json()
    assert [(t["name"], t["role"]) for t in teamv["items"]] == [("Analyst", "lead")]
    assert client.get(f"/api/v1/decisions/{a['decision_id']}", headers=H["Viewer"]).json()["status"] == "Screening"
    opts = client.get(f"{B}/deals/options", headers=H["Viewer"]).json()
    assert opts["stages"][0]["key"] == "sourced" and "marketplace" in opts["business_models"]


def test_profile_edits_keep_history_and_detect_conflicts(client, team):  # noqa: F811
    H, _ = team
    d = _create(client, H["Analyst"])
    did, v = d["decision_id"], d["version_no"]
    r = client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"],
                     json={"stage": "diligence", "proposed_cheque": "10000000", "expected_version": v})
    assert r.status_code == 200 and r.json()["version_no"] == v + 1 and r.json()["stage_label"] == "Diligence"
    stale = client.patch(f"{B}/decisions/{did}/profile", headers=H["Partner"],
                         json={"pre_money_valuation": "1", "expected_version": v})
    assert stale.status_code == 409 and stale.json()["code"] == "VERSION_CONFLICT"
    for bad, code in (({"stage": "unicorn"}, "INVALID_STAGE"), ({"currency": "rupees"}, "INVALID_CURRENCY"),
                      ({"target_ownership_pct": "140"}, "INVALID_NUMBER"), ({"round_size": "-5"}, "INVALID_NUMBER"),
                      ({"business_model": "magic"}, "INVALID_BUSINESS_MODEL"), ({"company_name": " "}, "COMPANY_NAME_REQUIRED")):
        r = client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"], json=bad)
        assert r.status_code == 422 and r.json()["code"] == code, (bad, r.text)
    assert client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"], json={"unknown": 1}).status_code == 422
    acts = client.get(f"{B}/decisions/{did}/activity", headers=H["Viewer"]).json()["items"]
    kinds = [a["kind"] for a in acts]
    assert kinds.index("profile_updated") < kinds.index("deal_created")             # newest first
    upd = next(a for a in acts if a["kind"] == "profile_updated")
    assert upd["detail"]["changes"]["stage"] == ["screening", "diligence"]
    assert upd["detail"]["changes"]["proposed_cheque"] == [None, "10000000"] and upd["actor"] == "Analyst"
    assert any(a["kind"] == "stage_changed" and "Screening to Diligence" in a["summary"] for a in acts)
    # owner must be a workspace member
    outsider = _user_id(client, H["Outsider"])
    r = client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"], json={"owner_user_id": outsider})
    assert r.status_code == 422 and r.json()["code"] == "NOT_A_MEMBER"
    me = _user_id(client, H["Partner"])
    assert client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"],
                        json={"owner_user_id": me}).json()["owner"]["name"] == "Partner"
    assert client.get(f"{B}/deals?mine=true", headers=H["Partner"]).json()["count"] == 1


def test_roles_and_tenancy(client, team):  # noqa: F811
    H, _ = team
    did = _create(client, H["Analyst"])["decision_id"]
    assert client.get(f"{B}/decisions/{did}/profile", headers=H["Viewer"]).status_code == 200
    for role in ("Viewer", "Founder"):
        assert client.patch(f"{B}/decisions/{did}/profile", headers=H[role], json={"city": "Pune"}).status_code == 403
        assert client.post(f"{B}/deals", headers=H[role], json={"company_name": "x"}).status_code == 403
        assert client.post(f"{B}/decisions/{did}/notes", headers=H[role], json={"body": "x"}).status_code == 403
    assert client.get(f"{B}/decisions/{did}/profile", headers=H["Founder"]).status_code == 403
    assert client.get(f"{B}/deals", headers=H["Founder"]).status_code == 403
    for path in ("profile", "team", "people", "notes", "tasks", "activity"):
        assert client.get(f"{B}/decisions/{did}/{path}", headers=H["Outsider"]).status_code == 404
    assert client.patch(f"{B}/decisions/{did}/profile", headers=H["Outsider"], json={"city": "x"}).status_code == 404


def test_archive_blocks_changes_until_restored(client, team):  # noqa: F811
    H, _ = team
    did = _create(client, H["Analyst"])["decision_id"]
    assert client.post(f"{B}/decisions/{did}/archive", headers=H["Analyst"], json={"reason": ""}).status_code == 422
    r = client.post(f"{B}/decisions/{did}/archive", headers=H["Analyst"], json={"reason": "Passed at screening"})
    assert r.status_code == 200 and r.json()["archived"] is True
    assert client.get(f"{B}/deals", headers=H["Viewer"]).json()["count"] == 0
    assert client.get(f"{B}/deals?archived=true", headers=H["Viewer"]).json()["count"] == 1
    blocked = client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"], json={"city": "Pune"})
    assert blocked.status_code == 409 and blocked.json()["code"] == "DEAL_ARCHIVED"
    assert client.post(f"{B}/decisions/{did}/tasks", headers=H["Analyst"], json={"title": "x"}).status_code == 409
    assert client.post(f"{B}/decisions/{did}/notes", headers=H["Analyst"],
                       json={"kind": "note", "body": "Post-mortem: valuation gap"}).status_code == 201
    assert client.post(f"{B}/decisions/{did}/unarchive", headers=H["Partner"]).json()["archived"] is False
    assert client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"], json={"city": "Pune"}).status_code == 200
    kinds = [a["kind"] for a in client.get(f"{B}/decisions/{did}/activity", headers=H["Viewer"]).json()["items"]]
    assert "archived" in kinds and "unarchived" in kinds


def test_team_people_and_notes(client, team):  # noqa: F811
    H, _ = team
    did = _create(client, H["Analyst"])["decision_id"]
    partner = _user_id(client, H["Partner"])
    r = client.post(f"{B}/decisions/{did}/team", headers=H["Analyst"], json={"user_id": partner, "role": "partner"})
    assert r.status_code == 201 and len(r.json()["items"]) == 2
    bad = client.post(f"{B}/decisions/{did}/team", headers=H["Analyst"],
                      json={"user_id": _user_id(client, H["Outsider"]), "role": "analyst"})
    assert bad.status_code == 422 and bad.json()["code"] == "NOT_A_MEMBER"
    member_id = next(t["id"] for t in r.json()["items"] if t["user_id"] == partner)
    assert len(client.post(f"{B}/decisions/{did}/team/{member_id}/remove", headers=H["Analyst"]).json()["items"]) == 1

    founder = client.post(f"{B}/decisions/{did}/people", headers=H["Analyst"], json={
        "name": "Asha Rao (synthetic)", "title": "CEO", "is_founder": True, "equity_pct": "42.5",
        "basis": "management_claim", "background": "Ex-category manager (claimed in deck)"})
    assert founder.status_code == 201 and founder.json()["basis"] == "management_claim"
    pid = founder.json()["id"]
    assert client.patch(f"{B}/people/{pid}", headers=H["Analyst"], json={"basis": "verified"}).json()["basis"] == "verified"
    assert client.patch(f"{B}/people/{pid}", headers=H["Analyst"], json={"equity_pct": "120"}).status_code == 422
    client.post(f"{B}/people/{pid}/deactivate", headers=H["Analyst"])
    assert client.get(f"{B}/decisions/{did}/people", headers=H["Viewer"]).json()["items"] == []
    assert len(client.get(f"{B}/decisions/{did}/people?include_inactive=true", headers=H["Viewer"]).json()["items"]) == 1
    assert client.patch(f"{B}/people/{pid}", headers=H["Outsider"], json={"title": "x"}).status_code == 404

    n1 = client.post(f"{B}/decisions/{did}/notes", headers=H["Analyst"],
                     json={"kind": "meeting", "title": "Founder call", "body": "First version"}).json()
    n2 = client.post(f"{B}/decisions/{did}/notes", headers=H["Analyst"],
                     json={"kind": "meeting", "title": "Founder call", "body": "Corrected", "supersedes": n1["id"]})
    assert n2.status_code == 201
    current = client.get(f"{B}/decisions/{did}/notes", headers=H["Viewer"]).json()["items"]
    assert [n["body"] for n in current] == ["Corrected"]
    every = client.get(f"{B}/decisions/{did}/notes?include_superseded=true", headers=H["Viewer"]).json()["items"]
    assert {(n["body"], n["superseded"]) for n in every} == {("Corrected", False), ("First version", True)}


def test_tasks_information_requests_and_inbox(client, team):  # noqa: F811
    H, _ = team
    did = _create(client, H["Analyst"])["decision_id"]
    me = _user_id(client, H["Analyst"])
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    req = client.post(f"{B}/decisions/{did}/tasks", headers=H["Analyst"], json={
        "kind": "information_request", "title": "Monthly cohort data FY24-FY25", "priority": "critical",
        "workstream": "financial", "assignee_id": me, "due_date": yesterday})
    assert req.status_code == 201 and req.json()["overdue"] is True
    client.post(f"{B}/decisions/{did}/tasks", headers=H["Analyst"], json={"title": "Reference calls", "priority": "low"})
    tid = req.json()["id"]
    closing = client.patch(f"{B}/tasks/{tid}", headers=H["Analyst"], json={"status": "done"})
    assert closing.status_code == 422 and closing.json()["code"] == "RESOLUTION_REQUIRED"
    assert client.patch(f"{B}/tasks/{tid}", headers=H["Analyst"], json={"status": "waiting_on_company"}).json()["status"] \
        == "waiting_on_company"
    inbox = client.get(f"{B}/tasks?mine=true", headers=H["Analyst"]).json()["items"]
    assert [i["title"] for i in inbox] == ["Monthly cohort data FY24-FY25"] and inbox[0]["company_name"] == "Synthetic Oat Co"
    done = client.patch(f"{B}/tasks/{tid}", headers=H["Analyst"],
                        json={"status": "done", "resolution": "Received cohort workbook v2"}).json()
    assert done["closed_at"] and done["overdue"] is False
    assert [t["title"] for t in client.get(f"{B}/tasks", headers=H["Analyst"]).json()["items"]] == ["Reference calls"]
    every = client.get(f"{B}/decisions/{did}/tasks", headers=H["Viewer"]).json()["items"]
    assert [t["title"] for t in every][-1] == "Monthly cohort data FY24-FY25"           # closed sorted last
    assert client.patch(f"{B}/tasks/{tid}", headers=H["Outsider"], json={"status": "open"}).status_code == 404
    assert client.get(f"{B}/tasks", headers=H["Outsider"]).json()["items"] == []
    assert client.post(f"{B}/decisions/{did}/tasks", headers=H["Analyst"],
                       json={"title": "x", "due_date": "31/12/2026"}).status_code == 422


def test_legacy_deal_gets_a_profile_on_first_edit(client, team):  # noqa: F811
    H, _ = team
    legacy = client.post("/api/v1/decisions/", headers=H["Analyst"],
                         json={"title": "Legacy deal", "startup_name": "Legacy Foods"}).json()
    did = legacy["id"]
    view = client.get(f"{B}/decisions/{did}/profile", headers=H["Viewer"]).json()
    assert view["profile_exists"] is False and view["company_name"] == "Legacy Foods" and view["stage"] == "sourced"
    r = client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"], json={"sector": "Food", "expected_version": 0})
    assert r.status_code == 200 and r.json()["profile_exists"] is True and r.json()["sector"] == "Food"
    assert client.get(f"{B}/deals", headers=H["Viewer"]).json()["count"] == 1


def test_activity_and_notes_are_append_only_in_the_database(client, team):  # noqa: F811
    H, _ = team
    did = _create(client, H["Analyst"])["decision_id"]
    client.post(f"{B}/decisions/{did}/notes", headers=H["Analyst"], json={"body": "x"})
    s = TestingSessionLocal()
    try:
        for stmt in ("UPDATE deal_activity SET summary = 'x'", "DELETE FROM deal_activity",
                     "UPDATE deal_notes SET body = 'y'", "DELETE FROM deal_notes", "DELETE FROM deal_profiles",
                     "DELETE FROM deal_tasks"):
            with pytest.raises(DBAPIError):
                s.execute(text(stmt))
            s.rollback()
    finally:
        s.close()
