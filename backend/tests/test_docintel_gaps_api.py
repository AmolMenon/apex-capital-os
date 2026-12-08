"""Data room API (Postgres): CSV upload, document-type classification with analyst override, duplicate detection
across filenames, role policy and tenant isolation. Synthetic files only."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import TestingSessionLocal
from tests.support import doc_fixtures as F
from tests.support import finance_packs as FP
from tests.test_ci_api import team  # noqa: F401  (fixture)

B = "/api/v2"
CSV = b"order_id,order_date,sku,qty,net_value\n" + b"".join(f"O{i},2025-09-01,SKU-1,1,{100 + i}\n".encode()
                                                             for i in range(80))


def _deal(client, h):
    r = client.post(f"{B}/deals", headers=h, json={"company_name": "Synthetic Dataroom Co"})
    assert r.status_code == 201, r.text
    return r.json()["decision_id"]


def _up(client, h, did, name, data):
    return client.post(f"{B}/decisions/{did}/documents", headers=h, files={"file": (name, data)})


def test_csv_upload_classification_and_override(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    r = _up(client, H["Analyst"], did, "Synthetic_orders_Sep25.csv", CSV)
    assert r.status_code == 201, r.text
    assert r.json()["format"] == "csv" and r.json()["segment_count"] == 2
    assert _up(client, H["Analyst"], did, "Orbit_Pet_Cap_Table.xlsx", FP.p5_cap_table()).status_code == 201
    assert _up(client, H["Analyst"], did, "notes.txt", b"hello").status_code == 422
    docs = {d["filename"]: d for d in client.get(f"{B}/decisions/{did}/documents", headers=H["Viewer"]).json()["items"]}
    assert docs["Synthetic_orders_Sep25.csv"]["classification"]["doc_type"] == "customer_data"
    cap = docs["Orbit_Pet_Cap_Table.xlsx"]["classification"]
    assert cap["doc_type"] == "cap_table" and cap["method"] == "rules" and cap["detail"]["rules"]

    did_doc = docs["Synthetic_orders_Sep25.csv"]["document_id"]
    body = {"doc_type": "operations", "reason": "this export is an inventory movement log, not orders"}
    assert client.post(f"{B}/documents/{did_doc}/classification", headers=H["Viewer"], json=body).status_code == 403
    assert client.post(f"{B}/documents/{did_doc}/classification", headers=H["Outsider"], json=body).status_code == 404
    bad = client.post(f"{B}/documents/{did_doc}/classification", headers=H["Analyst"],
                      json={"doc_type": "rumour", "reason": "nope"})
    assert bad.status_code == 422 and bad.json()["code"] == "INVALID_DOC_TYPE"
    ov = client.post(f"{B}/documents/{did_doc}/classification", headers=H["Analyst"], json=body)
    assert ov.status_code == 201 and ov.json()["doc_type"] == "operations" and ov.json()["method"] == "analyst"
    docs = {d["filename"]: d for d in client.get(f"{B}/decisions/{did}/documents", headers=H["Viewer"]).json()["items"]}
    assert docs["Synthetic_orders_Sep25.csv"]["classification"]["detail"]["reason"].startswith("this export")

    s = TestingSessionLocal()
    try:
        for stmt in ("UPDATE doc_classifications SET doc_type = 'other'", "DELETE FROM doc_classifications"):
            with pytest.raises(DBAPIError):
                s.execute(text(stmt))
                s.flush()
            s.rollback()
    finally:
        s.close()


def test_duplicates_across_filenames(client, team):  # noqa: F811
    H, _ = team
    did = _deal(client, H["Analyst"])
    mis = FP.p1_mis()      # built once: openpyxl stamps the save time, so two builds can differ by a second
    assert _up(client, H["Analyst"], did, "MIS_final.xlsx", mis).status_code == 201
    assert _up(client, H["Analyst"], did, "MIS_final (1).xlsx", mis).status_code == 201   # same bytes
    big = CSV + b"".join(f"O{i},2025-09-02,SKU-2,2,{200 + i}\n".encode() for i in range(80, 200))
    edited = big.replace(b"O199,2025-09-02,SKU-2,2,399", b"O199,2025-09-02,SKU-2,2,400")
    assert _up(client, H["Analyst"], did, "orders_v1.csv", big).status_code == 201
    assert _up(client, H["Analyst"], did, "orders_v2.csv", edited).status_code == 201           # one block differs
    assert _up(client, H["Analyst"], did, "memo.docx", F.docx_file()).status_code == 201
    got = client.get(f"{B}/decisions/{did}/documents/duplicates", headers=H["Viewer"]).json()
    assert [sorted(d["filename"] for d in g["documents"]) for g in got["exact"]] == \
        [["MIS_final (1).xlsx", "MIS_final.xlsx"]]
    pairs = {tuple(sorted(d["filename"] for d in n["documents"])): n for n in got["near"]}
    assert set(pairs) == {("orders_v1.csv", "orders_v2.csv")}
    n = pairs[("orders_v1.csv", "orders_v2.csv")]
    # 201 rows = 5 blocks of up to 50; only the last differs: 4 shared of 6 distinct = 0.6667
    assert n["kind"] == "overlapping" and n["shared_segments"] == 4 and n["similarity"] == 0.6667
    assert client.get(f"{B}/decisions/{did}/documents/duplicates", headers=H["Outsider"]).status_code == 404
    assert client.get(f"{B}/decisions/{did}/documents/duplicates", headers=H["Founder"]).status_code == 403
