"""M12: the operator tool that puts a user in a team workspace (scripts/add_workspace_member.py). Synthetic users."""
from __future__ import annotations

import uuid

import pytest

import db.models as m
from core.config import settings
from scripts import add_workspace_member as W
from tests.conftest import TestingSessionLocal


@pytest.fixture
def auth(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_AUTH", True)


def _user(client, tag):
    e, p = f"{tag}-{uuid.uuid4().hex[:6]}@example.test", "Synthetic-pass-123"
    assert client.post("/api/v1/auth/register", json={"email": e, "password": p, "name": tag}).status_code == 200
    t = client.post("/api/v1/auth/login", data={"username": e, "password": p}).json()["access_token"]
    return e, {"Authorization": f"Bearer {t}"}


def _deals(client, h):
    return {d["decision_id"] for d in client.get("/api/v2/deals", headers=h).json()["items"]}


def test_a_colleague_joins_the_team_workspace_and_shares_its_deals(client, auth):
    pe, ph = _user(client, "partner")
    ae, ah = _user(client, "analyst")
    r0 = client.post("/api/v2/deals", headers=ph, json={"company_name": "Synthetic Co"})
    deal = r0.json()["decision_id"]
    assert deal not in _deals(client, ah)

    s = TestingSessionLocal()
    code, msgs = W.run(s, ae, workspace_of=pe)
    s.close()
    assert code == 0 and any("added to workspace" in x for x in msgs) and any("left workspace" in x for x in msgs)
    assert deal in _deals(client, ah)
    # one workspace again: creating a deal needs no workspace choice, and the partner sees it
    mine = client.post("/api/v2/deals", headers=ah, json={"company_name": "Synthetic Two"})
    assert mine.status_code == 201, mine.text
    assert mine.json()["decision_id"] in _deals(client, ph)
    # running it again changes nothing
    s = TestingSessionLocal()
    code, msgs = W.run(s, ae, workspace_of=pe)
    s.close()
    assert code == 0 and "already a member" in msgs[0]


def test_a_workspace_that_holds_deals_is_never_left(client, auth):
    pe, ph = _user(client, "partner")
    ae, ah = _user(client, "analyst")
    own = client.post("/api/v2/deals", headers=ah, json={"company_name": "Analyst's own deal"}).json()["decision_id"]
    s = TestingSessionLocal()
    code, msgs = W.run(s, ae, workspace_of=pe)
    s.close()
    assert code == 3 and "holds 1 deal" in msgs[0]
    assert own in _deals(client, ah)                                   # nothing changed
    s = TestingSessionLocal()
    uid = s.query(m.User).filter_by(email=ae).one().id
    assert s.query(m.WorkspaceMembership).filter_by(user_id=uid).count() == 1
    code, _ = W.run(s, ae, workspace_of=pe, keep_other=True)           # explicit: keep both
    assert code == 0 and s.query(m.WorkspaceMembership).filter_by(user_id=uid).count() == 2
    s.close()


def test_unknown_users_and_workspaces_are_reported():
    s = TestingSessionLocal()
    assert W.run(s, "nobody@example.test", workspace_id=1)[0] == 1
    s.close()
