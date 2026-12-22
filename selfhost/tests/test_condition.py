# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""People state the condition in their own words when taking and returning gear."""
import os
import sys
import tempfile

os.environ.setdefault("SHELFIE_DATA", tempfile.mkdtemp())
os.environ["SHELFIE_AI"] = "off"
os.environ["SHELFIE_PUSH"] = "off"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from devserver import db  # noqa: E402
from devserver.app import app  # noqa: E402

PHOTO = "/storage/v1/object/public/inventory-photos/checkouts/p.jpg"


@pytest.fixture()
def client():
    c = db.conn()
    for t in ("checkouts", "equipment", "equipment_units", "approval_switch"):
        c.execute(f"DELETE FROM {t}")
    c.execute("INSERT INTO equipment (id,name) VALUES ('e1','Sony FX3')")
    c.execute("INSERT INTO equipment_units (id,equipment_id,unit_label,status,condition) VALUES ('u1','e1','#1','available','excellent')")
    return TestClient(app)


def take(client, condition):
    return client.post("/rest/v1/rpc/checkout_unit", json={"p_unit_id": "u1", "p_borrower_name": "Maya R.", "p_checkout_condition": condition, "p_checkout_photo_url": PHOTO})


def give_back(client, condition, repair=False):
    return client.post("/rest/v1/rpc/return_unit", json={"p_unit_id": "u1", "p_returned_by_name": "Maya R.", "p_return_condition": condition,
                                                         "p_return_photo_url": PHOTO, "p_mark_maintenance": repair})


def unit():
    return db.conn().execute("SELECT status, condition FROM equipment_units WHERE id='u1'").fetchone()


def test_condition_is_saved_in_the_persons_own_words(client):
    assert take(client, "  Good,   all parts, small scratch\non the screen ").status_code == 200
    co = db.conn().execute("SELECT checkout_condition FROM checkouts").fetchone()
    assert co["checkout_condition"] == "Good, all parts, small scratch on the screen"
    assert give_back(client, "Same as before, all parts back").status_code == 200
    co = db.conn().execute("SELECT return_condition FROM checkouts").fetchone()
    assert co["return_condition"] == "Same as before, all parts back"


def test_condition_must_be_stated(client):
    for empty in ("", "   ", "a"):
        r = take(client, empty)
        assert r.status_code == 400 and "describe the condition" in r.json()["message"]
    assert take(client, "x" * 301).status_code == 400
    assert take(client, "OK").status_code == 200
    r = give_back(client, " ")
    assert r.status_code == 400 and "returning" in r.json()["message"]


def test_the_units_own_condition_stays_as_the_admin_set_it(client):
    take(client, "a bit dusty")
    assert unit()["condition"] == "excellent"
    give_back(client, "lens cap missing", repair=True)
    assert tuple(unit()) == ("maintenance", "excellent")
