"""Acceptance F3: the deal's pipeline stage follows the workflow. Starting diligence moves it to Diligence,
submitting an IC report to IC review, and the IC's recorded decision sets the stage it implies. The workflow never
moves a deal back, never moves a deal that is on hold, and every automatic change is in the activity timeline."""
from tests.test_ci_api import team  # noqa: F401  (fixture)
from tests.test_risk_register_ic_review import B, _deal, _report


def _stage(client, h, did):
    return client.get(f"{B}/decisions/{did}/profile", headers=h).json()["stage"]


def _auto(client, h, did):
    items = client.get(f"{B}/decisions/{did}/activity", headers=h).json()["items"]
    return [a for a in items if a["kind"] == "stage_changed" and (a.get("detail") or {}).get("automatic")]


def test_stage_follows_diligence_submission_and_decision(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    assert _stage(client, H["Analyst"], did) == "sourced"
    r = client.post(f"{B}/decisions/{did}/diligence-runs", headers=H["Analyst"], json={"playbook": "consumer"})
    assert r.status_code == 202, r.text
    assert _stage(client, H["Analyst"], did) == "diligence"
    rid = _report(client, H["Analyst"], did)
    rv = lambda h, **b: client.post(f"{B}/ic-reports/{rid}/review", headers=h, json=b)  # noqa: E731
    assert rv(H["Analyst"], action="submitted").status_code == 201
    assert _stage(client, H["Analyst"], did) == "ic_review"
    # a second diligence run does not move the deal back
    assert client.post(f"{B}/decisions/{did}/diligence-runs", headers=H["Analyst"],
                       json={"playbook": "consumer"}).status_code == 202
    assert _stage(client, H["Analyst"], did) == "ic_review"
    assert rv(H["Partner"], action="approved").status_code == 201
    ok = rv(H["Partner"], action="decision_recorded", decision="pass",
            rationale="Runway under six months with no bridge commitment; revisit after the next quarter's numbers.")
    assert ok.status_code == 201, ok.text
    assert _stage(client, H["Analyst"], did) == "passed"
    auto = _auto(client, H["Viewer"], did)
    assert {(a["detail"]["from"], a["detail"]["to"]) for a in auto} == {
        ("sourced", "diligence"), ("diligence", "ic_review"), ("ic_review", "passed")}
    assert all(a["detail"]["reason"] for a in auto)


def test_the_workflow_does_not_move_a_deal_on_hold(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    p = client.patch(f"{B}/decisions/{did}/profile", headers=H["Analyst"], json={"stage": "on_hold"})
    assert p.status_code == 200, p.text
    assert client.post(f"{B}/decisions/{did}/diligence-runs", headers=H["Analyst"],
                       json={"playbook": "consumer"}).status_code == 202
    assert _stage(client, H["Analyst"], did) == "on_hold" and not _auto(client, H["Analyst"], did)
