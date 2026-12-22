# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

os.environ["SHELFIE_DATA"] = tempfile.mkdtemp()
os.environ["SHELFIE_AI"] = "off"
os.environ["SHELFIE_PUSH"] = "off"  # the tests call tick() themselves
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from devserver import db, push  # noqa: E402
from devserver.app import app  # noqa: E402

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
EP = "https://push.example/send/abc123"


def sub(endpoint=EP):
    return {"endpoint": endpoint, "keys": {"p256dh": "p", "auth": "a"}}


def add_checkout(cid, name, due, returned=False):
    c = db.conn()
    eq = f"eq-{cid}"
    c.execute("INSERT INTO equipment (id,name) VALUES (?,?)", (eq, name))
    c.execute(
        "INSERT INTO checkouts (id,equipment_id,unit_id,borrower_name,expected_return_at,returned_at,checked_out_at) VALUES (?,?,?,?,?,?,?)",
        (cid, eq, "u-" + cid, "Maya R.", db.norm_ts(due.isoformat()) if due else None, db.norm_ts(NOW.isoformat()) if returned else None, db.norm_ts(NOW.isoformat())),
    )


@pytest.fixture()
def client():
    c = TestClient(app)
    db.conn().executescript("DELETE FROM push_subs; DELETE FROM push_links; DELETE FROM manager_alerts; DELETE FROM checkouts; DELETE FROM equipment;")
    return c


class Recorder:
    def __init__(self):
        self.sent = []

    def __call__(self, sub, payload):
        self.sent.append((sub["endpoint"], payload))


def test_key_and_subscribe_validation(client):
    k = client.get("/push/key").json()["key"]
    assert len(k) == 87  # an uncompressed P-256 point, base64url
    assert client.get("/push/key").json()["key"] == k  # stable across calls
    assert client.post("/push/subscribe", json={"subscription": {"endpoint": "http://insecure", "keys": {}}}).status_code == 400
    add_checkout("c1", "Sony FX3", NOW + timedelta(hours=5))
    r = client.post("/push/subscribe", json={"subscription": sub(), "checkout_ids": ["c1", "missing"]})
    assert r.json() == {"ok": True, "linked": 1}


def test_manager_endpoint_needs_manager_role(client):
    assert client.post("/push/manager", json={"subscription": sub()}).status_code == 403


def test_soon_then_late_then_repeat_then_stop_on_return(client):
    due = NOW + timedelta(hours=3)
    add_checkout("c1", "Sony FX3", due)
    client.post("/push/subscribe", json={"subscription": sub(), "checkout_ids": ["c1"]})
    rec = Recorder()

    assert push.tick(rec, NOW) == 0  # 3 h out: nothing yet
    assert push.tick(rec, due - timedelta(minutes=30)) == 1 and "soon" in rec.sent[-1][1]["title"]
    assert push.tick(rec, due - timedelta(minutes=20)) == 0  # only once
    assert push.tick(rec, due + timedelta(minutes=5)) == 1 and rec.sent[-1][1]["title"] == "Sony FX3 is late"
    assert push.tick(rec, due + timedelta(hours=1)) == 0  # not yet time to repeat
    assert push.tick(rec, due + timedelta(hours=7)) == 1  # repeat after 6 h

    db.conn().execute("UPDATE checkouts SET returned_at=? WHERE id='c1'", (db.norm_ts(NOW.isoformat()),))
    assert push.tick(rec, due + timedelta(hours=20)) == 0
    assert db.conn().execute("SELECT COUNT(*) n FROM push_links").fetchone()["n"] == 0


def test_items_due_together_are_one_notification(client):
    due = NOW - timedelta(hours=1)
    for i, n in enumerate(["Sony FX3", "Rode mic", "Tripod"]):
        add_checkout(f"c{i}", n, due)
    client.post("/push/subscribe", json={"subscription": sub(), "checkout_ids": ["c0", "c1", "c2"]})
    rec = Recorder()
    assert push.tick(rec, NOW) == 1
    assert "+2 more" in rec.sent[0][1]["title"]


def test_dead_subscription_is_removed(client):
    add_checkout("c1", "Sony FX3", NOW - timedelta(hours=1))
    client.post("/push/subscribe", json={"subscription": sub(), "checkout_ids": ["c1"]})

    def gone(s, p):
        raise push.Gone()

    push.tick(gone, NOW)
    assert db.conn().execute("SELECT COUNT(*) n FROM push_subs").fetchone()["n"] == 0


def test_managers_get_one_alert_per_late_item(client):
    add_checkout("c1", "Sony FX3", NOW - timedelta(hours=2))
    add_checkout("c2", "Rode mic", NOW + timedelta(hours=2))
    push._save({"endpoint": EP + "/mgr", "p256dh": "p", "auth": "a"}, True)
    rec = Recorder()
    assert push.tick(rec, NOW) == 1 and rec.sent[0][1]["title"] == "Sony FX3 is late" and "Maya R." in rec.sent[0][1]["body"]
    assert push.tick(rec, NOW + timedelta(minutes=5)) == 0
