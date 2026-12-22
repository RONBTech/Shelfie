# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

os.environ["SHELFIE_DATA"] = tempfile.mkdtemp()
os.environ["SHELFIE_AI"] = "off"
os.environ["SHELFIE_PUSH"] = "off"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from devserver import db, photogate, push  # noqa: E402
from devserver.app import app  # noqa: E402

PHOTO = "https://shelfie.example/storage/v1/object/public/inventory-photos/checkouts/p.jpg"
SAVED = "/storage/v1/object/public/inventory-photos/checkouts/p.jpg"  # saved without the web address


@pytest.fixture()
def api():
    client = TestClient(app)
    c = db.conn()
    for t in ("take_requests", "take_request_units", "approval_switch", "checkouts", "equipment", "equipment_units", "push_subs", "push_links", "push_requests"):
        c.execute(f"DELETE FROM {t}")
    c.execute("INSERT INTO equipment (id,name) VALUES ('e1','Sony FX3'),('e2','Rode mic')")
    c.execute("INSERT INTO equipment_units (id,equipment_id,unit_label,status) VALUES ('u1','e1','#1','available'),('u2','e2','#1','available')")
    for who, role in (("boss", "admin"), ("helper", "manager")):
        db.create_user(f"{who}@shelfie.local", "a-test-password", role)

    def call(fn, body=None, who=None):
        headers = {}
        if who:
            r = client.post("/auth/v1/token?grant_type=password", json={"email": f"{who}@shelfie.local", "password": "a-test-password"})
            headers["Authorization"] = f"Bearer {r.json()['access_token']}"
        return client.post(f"/rest/v1/rpc/{fn}", json=body or {}, headers=headers)

    call.client = client
    return call


def form(hours=5, **extra):
    due = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
    return {"p_borrower_name": "Maya R.", "p_purpose": "Patan shoot", "p_expected_return_at": due, "p_checkout_condition": "good", "p_checkout_photo_url": PHOTO, **extra}


def status(unit="u1"):
    return db.conn().execute("SELECT status FROM equipment_units WHERE id=?", (unit,)).fetchone()["status"]


def test_off_by_default_and_taking_works_as_before(api):
    assert api("take_approvals").json()["required"] is False
    assert api("checkout_unit", form(p_unit_id="u1")).status_code == 200 and status() == "checked_out"
    assert api("request_take", form(p_unit_ids=["u2"])).status_code == 400


def test_only_admins_can_switch_and_approve(api):
    for who in (None, "helper"):
        assert api("set_take_approval", {"p_required": True}, who).status_code == 403
    assert api("set_take_approval", {"p_required": True}, "boss").json() == {"required": True}
    rid = api("request_take", form(p_unit_ids=["u1"])).json()["id"]
    for who in (None, "helper"):
        assert api("decide_take_request", {"p_request_id": rid, "p_approve": True}, who).status_code == 403
    assert status() == "available"


def test_request_then_approve_records_who_and_when(api):
    api("set_take_approval", {"p_required": True}, "boss")
    refused = api("checkout_unit", form(p_unit_id="u1"))  # the old way in is closed
    assert refused.status_code == 400 and "approve" in refused.json()["message"] and status() == "available"
    assert api("checkout_unit", form(p_unit_id="u1"), "helper").status_code == 400

    r = api("request_take", form(p_unit_ids=["u1", "u2"])).json()
    assert status() == "available"
    again = api("request_take", form(p_unit_ids=["u1"], p_borrower_name="Sam K."))  # held for Maya
    assert again.status_code == 400 and "Maya R." in again.json()["message"]
    assert api("checkout_unit", form(p_unit_id="u1"), "boss").status_code == 400

    assert api("decide_take_request", {"p_request_id": r["id"], "p_approve": True}, "boss").json() == {"status": "approved"}
    assert status("u1") == status("u2") == "checked_out"
    rows = db.conn().execute("SELECT * FROM checkouts").fetchall()
    assert len(rows) == 2 and all(x["borrower_name"] == "Maya R." and x["purpose"] == "Patan shoot" and x["checkout_photo_url"] == SAVED for x in rows)
    twice = api("decide_take_request", {"p_request_id": r["id"], "p_approve": True}, "boss")
    assert twice.status_code == 400 and "already approved" in twice.json()["message"]

    db.conn().execute("DELETE FROM equipment")  # the log survives deleted gear
    log = api("take_approvals", {}, "helper").json()
    entry = log["requests"][0]
    assert entry["borrower_name"] == "Maya R." and entry["items"] == ["Rode mic", "Sony FX3"]
    assert entry["decided_by"] == "boss@shelfie.local" and entry["requested_at"] <= entry["decided_at"] and "token" not in entry
    assert [(x["required"], x["changed_by"]) for x in log["changes"]] == [(True, "boss@shelfie.local")]


def test_borrowers_see_only_who_is_waiting_and_their_own_answer(api):
    api("set_take_approval", {"p_required": True}, "boss")
    r = api("request_take", form(p_unit_ids=["u1"])).json()
    seen = api("take_approvals", {"p_mine": {r["id"]: "wrong"}}).json()
    assert seen["requests"] == [] and seen["changes"] == [] and seen["mine"] == []
    assert set(seen["waiting"][0]) == {"id", "borrower_name", "requested_at", "unit_ids"}
    api("decide_take_request", {"p_request_id": r["id"], "p_approve": False, "p_note": "Needed tomorrow"}, "boss")
    mine = api("take_approvals", {"p_mine": {r["id"]: r["token"]}}).json()
    assert mine["waiting"] == [] and (mine["mine"][0]["status"], mine["mine"][0]["decision_note"]) == ("declined", "Needed tomorrow")
    assert status() == "available" and api("request_take", form(p_unit_ids=["u1"])).status_code == 200  # free again


def test_cancel_needs_the_token_and_frees_the_gear(api):
    api("set_take_approval", {"p_required": True}, "boss")
    r = api("request_take", form(p_unit_ids=["u1"])).json()
    assert api("cancel_take_request", {"p_request_id": r["id"]}).status_code == 400
    assert api("cancel_take_request", {"p_request_id": r["id"], "p_token": r["token"]}).status_code == 200
    assert api("decide_take_request", {"p_request_id": r["id"], "p_approve": True}, "boss").status_code == 400
    assert api("request_take", form(p_unit_ids=["u1"])).status_code == 200


def test_approving_is_all_or_nothing(api):
    api("set_take_approval", {"p_required": True}, "boss")
    r = api("request_take", form(p_unit_ids=["u1", "u2"])).json()
    db.conn().execute("UPDATE equipment_units SET status='maintenance' WHERE id='u2'")
    assert api("decide_take_request", {"p_request_id": r["id"], "p_approve": True}, "boss").status_code == 400
    assert status("u1") == "available" and db.conn().execute("SELECT COUNT(*) n FROM checkouts").fetchone()["n"] == 0


def test_return_time_must_be_ahead(api):
    api("set_take_approval", {"p_required": True}, "boss")
    assert api("request_take", form(hours=-1, p_unit_ids=["u1"])).status_code == 400
    r = api("request_take", form(p_unit_ids=["u1"])).json()
    db.conn().execute("UPDATE take_requests SET expected_return_at='2020-01-01T00:00:00.000000+00:00'")
    late = api("decide_take_request", {"p_request_id": r["id"], "p_approve": True}, "boss")
    assert late.status_code == 400 and "passed" in late.json()["message"]


def test_an_admin_takes_directly_and_it_is_logged(api):
    api("set_take_approval", {"p_required": True}, "boss")
    assert api("checkout_unit", form(p_unit_id="u1", p_borrower_name="The Boss"), "boss").status_code == 200
    entry = api("take_approvals", {}, "boss").json()["requests"][0]
    assert (entry["status"], entry["borrower_name"], entry["decided_by"]) == ("approved", "The Boss", "boss@shelfie.local")


def test_a_request_needs_a_photo_of_every_item(api, monkeypatch):
    api("set_take_approval", {"p_required": True}, "boss")
    monkeypatch.setattr(photogate, "_load", lambda urls: ["img"])
    monkeypatch.setattr(photogate, "hook", lambda images, ids: {"e1": True, "e2": False})
    r = api("request_take", form(p_unit_ids=["u1", "u2"]))
    assert r.status_code == 400 and "Rode mic" in r.json()["message"]
    assert api("request_take", form(p_unit_ids=["u1"])).status_code == 200


def test_notifications(api):
    api("set_take_approval", {"p_required": True}, "boss")
    keys = {"p256dh": "p", "auth": "a"}
    for who in ("boss", "helper"):
        push._save({"endpoint": f"https://push.example/{who}", **keys}, True, f"{who}@shelfie.local")
    r = api("request_take", form(p_unit_ids=["u1", "u2"])).json()
    body = {"subscription": {"endpoint": "https://push.example/maya", "keys": keys}, "request_id": r["id"]}
    assert api.client.post("/push/subscribe", json={**body, "request_token": "wrong"}).json()["linked"] == 0
    assert api.client.post("/push/subscribe", json={**body, "request_token": r["token"]}).json()["linked"] == 1

    sent = []
    send = lambda sub, payload: sent.append((sub["endpoint"].rsplit("/", 1)[1], payload["title"]))  # noqa: E731
    push.notify_request(r["id"], send)
    assert sent == [("boss", "Maya R. wants to take Rode mic +1 more")]  # managers can't approve, so they aren't bothered
    api("decide_take_request", {"p_request_id": r["id"], "p_approve": True}, "boss")
    push.notify_decision(r["id"], send)
    assert sent[1:] == [("maya", "Approved: you can take Rode mic +1 more")]
    assert db.conn().execute("SELECT COUNT(*) n FROM push_links WHERE endpoint LIKE '%maya'").fetchone()["n"] == 2  # return reminders are on
