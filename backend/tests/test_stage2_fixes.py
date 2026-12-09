"""Defects found by the product-completion audit (2026-12-07).

* IC report LLM mode used a purpose the gateway rejects, so every live call raised.
* A deal could be created on another workspace's subject id, exposing that tenant's company name.
* Legacy v1 deal mutations checked membership only, so Viewer and Founder accounts could change deals.
"""
import pytest

from core.config import settings
from llm_gateway import config as llm_cfg
from reports.ic import compose as C
from reports.ic import service as S
from tests.test_ci_api import team  # noqa: F401  (fixture)


@pytest.mark.unit
def test_ic_report_llm_purpose_is_a_gateway_purpose(monkeypatch):
    assert C.LLM_PURPOSE in llm_cfg.PURPOSES
    monkeypatch.setattr(settings, "APEX_LLM_MODE", "live")
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setattr(settings, key, None, raising=False)
    assert not S.llm_available()                # no key: reported as unavailable, not a crash
    assert S.gateway_or_none(1) is None


def _deal(client, h, title="Synthetic Oat Co seed"):
    r = client.post("/api/v1/decisions/", headers=h, json={"title": title, "startup_name": "Synthetic Oat Co"})
    assert r.status_code == 200, r.text
    return r.json()


def test_viewers_and_founders_cannot_change_a_legacy_deal(client, team):  # noqa: F811
    H, _ = team
    deal = _deal(client, H["Analyst"])
    did = deal["id"]
    for role in ("Viewer", "Founder"):
        h = H[role]
        assert client.post("/api/v1/decisions/", headers=h, json={"title": "x"}).status_code == 403
        assert client.patch(f"/api/v1/decisions/{did}/status", headers=h, params={"status": "Closed"}).status_code == 403
        assert client.post(f"/api/v1/decisions/{did}/archive", headers=h, json={}).status_code == 403
        assert client.post(f"/api/v1/decisions/{did}/upload", headers=h,
                           files={"file": ("n.txt", b"note", "text/plain")}).status_code == 403
        assert client.post(f"/api/v1/decisions/{did}/human_decision", headers=h,
                           json={"decision": "Pass", "rationale": "x"}).status_code == 403
    assert client.get(f"/api/v1/decisions/{did}", headers=H["Viewer"]).status_code == 200   # reads still work
    assert client.patch(f"/api/v1/decisions/{did}/status", headers=H["Analyst"],
                        params={"status": "Diligence"}).status_code == 200


def test_a_deal_cannot_reuse_another_workspaces_subject(client, team):  # noqa: F811
    H, _ = team
    deal = _deal(client, H["Analyst"])
    r = client.post("/api/v1/decisions/", headers=H["Outsider"], json={"title": "probe", "subject_id": deal["subject_id"]})
    assert r.status_code == 404
    same_ws = client.post("/api/v1/decisions/", headers=H["Partner"],
                          json={"title": "Follow-on", "subject_id": deal["subject_id"]})
    assert same_ws.status_code == 200, same_ws.text
