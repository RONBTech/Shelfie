# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Photos keep working when the web address changes; repeated wrong passwords are refused."""
import os
import sys
import tempfile
from types import SimpleNamespace

os.environ.setdefault("SHELFIE_DATA", tempfile.mkdtemp())
os.environ["SHELFIE_AI"] = "off"
os.environ["SHELFIE_PUSH"] = "off"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from devserver import auth, db  # noqa: E402
from devserver.app import app  # noqa: E402

OLD = "https://old-link.trycloudflare.com/storage/v1/object/public/inventory-photos/"
REL = "/storage/v1/object/public/inventory-photos/"


@pytest.fixture()
def client():
    auth._misses.clear()
    c = db.conn()
    for t in ("checkouts", "equipment", "equipment_units", "take_requests", "approval_switch"):
        c.execute(f"DELETE FROM {t}")
    db.create_user("boss@shelfie.local", "a-test-password", "admin")
    db.create_user("other@shelfie.local", "a-test-password", "admin")
    yield TestClient(app)
    auth._misses.clear()


def sign_in(client, who="boss", password="a-test-password", **headers):
    return client.post("/auth/v1/token?grant_type=password", json={"email": f"{who}@shelfie.local", "password": password}, headers=headers)


def bearer(client, who="boss"):
    return {"Authorization": f"Bearer {sign_in(client, who).json()['access_token']}"}


def photo(table, col, row_id):
    return db.conn().execute(f"SELECT {col} FROM {table} WHERE id=?", (row_id,)).fetchone()[0]


def test_photos_are_saved_without_the_web_address(client):
    h = bearer(client)
    assert client.post("/rest/v1/equipment", json={"id": "e1", "name": "FX3", "photo_url": OLD + "equipment/a.jpg"}, headers=h).status_code == 201
    assert photo("equipment", "photo_url", "e1") == REL + "equipment/a.jpg"
    client.patch("/rest/v1/equipment?id=eq.e1", json={"photo_url": "http://192.168.1.5:8000/storage/v1/object/public/inventory-photos/equipment/b.jpg"}, headers=h)
    assert photo("equipment", "photo_url", "e1") == REL + "equipment/b.jpg"

    db.conn().execute("INSERT INTO equipment_units (id,equipment_id,unit_label,status) VALUES ('u1','e1','#1','available')")
    two = f"{OLD}checkouts/1.jpg {OLD}checkouts/2.jpg"
    r = client.post("/rest/v1/rpc/checkout_unit", json={"p_unit_id": "u1", "p_borrower_name": "Maya R.", "p_checkout_condition": "good", "p_checkout_photo_url": two})
    assert r.status_code == 200, r.text
    saved = db.conn().execute("SELECT checkout_photo_url FROM checkouts").fetchone()[0]
    assert saved == f"{REL}checkouts/1.jpg {REL}checkouts/2.jpg"


def test_other_links_are_left_alone(client):
    h = bearer(client)
    url = "https://example.com/pictures/fx3.jpg"
    client.post("/rest/v1/equipment", json={"id": "e2", "name": "Mic", "photo_url": url}, headers=h)
    assert photo("equipment", "photo_url", "e2") == url


def test_photos_saved_before_are_fixed(client):
    c = db.conn()
    c.execute("INSERT INTO equipment (id,name,photo_url) VALUES ('e3','Lens',?)", (OLD + "equipment/c.jpg",))
    c.execute("INSERT INTO checkouts (id,checkout_photo_url,return_photo_url) VALUES ('c1',?,?)", (f"{OLD}x.jpg {OLD}y.jpg", OLD + "z.jpg"))
    assert db.relative_photo_urls() == 3
    assert photo("equipment", "photo_url", "e3") == REL + "equipment/c.jpg"
    assert photo("checkouts", "checkout_photo_url", "c1") == f"{REL}x.jpg {REL}y.jpg"
    assert photo("checkouts", "return_photo_url", "c1") == REL + "z.jpg"
    assert db.relative_photo_urls() == 0


def test_too_many_wrong_passwords_locks_the_account_for_a_while(client, monkeypatch):
    for _ in range(auth.MAX_PER_ACCOUNT):
        assert sign_in(client, password="wrong").status_code == 400
    r = sign_in(client)  # even the right password waits
    assert r.status_code == 429 and "Try again in" in r.json()["msg"] and int(r.headers["Retry-After"]) > 0
    assert sign_in(client, "other").status_code == 200  # other accounts are not affected

    later = auth.time.time() + auth.WINDOW + 1
    monkeypatch.setattr(auth.time, "time", lambda: later)
    assert sign_in(client).status_code == 200


def test_a_right_password_clears_the_count(client):
    for _ in range(auth.MAX_PER_ACCOUNT - 1):
        sign_in(client, password="wrong")
    assert sign_in(client).status_code == 200
    for _ in range(auth.MAX_PER_ACCOUNT - 1):
        sign_in(client, password="wrong")
    assert sign_in(client).status_code == 200


def test_one_address_guessing_many_accounts_is_stopped(client):
    for i in range(auth.MAX_PER_ADDRESS):
        sign_in(client, f"nobody{i}", "wrong")
    assert sign_in(client, "other").status_code == 429


def test_address_comes_from_the_tunnel_only_when_it_runs_on_this_machine():
    req = lambda peer, **h: SimpleNamespace(client=SimpleNamespace(host=peer), headers=h)
    assert auth.client_address(req("127.0.0.1", **{"cf-connecting-ip": "203.0.113.9"})) == "203.0.113.9"
    assert auth.client_address(req("::1", **{"x-forwarded-for": "203.0.113.7, 10.0.0.1"})) == "203.0.113.7"
    assert auth.client_address(req("192.168.1.20", **{"cf-connecting-ip": "1.2.3.4"})) == "192.168.1.20"  # can't fake it from the network
