# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Pages and photos are sent once and small; stock, loans and sign-in are never stored by the browser."""
import io
import os
import sys
import tempfile

os.environ.setdefault("SHELFIE_DATA", tempfile.mkdtemp())
os.environ["SHELFIE_AI"] = "off"
os.environ["SHELFIE_PUSH"] = "off"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from devserver import db, storage, web  # noqa: E402
from devserver.app import ROOT, app  # noqa: E402

PHOTO = "/storage/v1/object/public/inventory-photos/"


@pytest.fixture()
def client():
    return TestClient(app)


def save(name, size=(1400, 1050), mode="RGB", fmt="JPEG", exif=None):
    f = storage.ROOT / "inventory-photos" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    Image.effect_noise(size, 60).convert(mode).save(f, fmt, **({"exif": exif} if exif else {}))
    return f


@pytest.mark.parametrize("url,file", [("/", "index.html"), ("/app.js", "app.js"), ("/styles.css", "styles.css"), ("/sw.js", "sw.js")])
def test_page_files_are_compressed_and_sent_once(client, url, file):
    r = client.get(url)
    assert r.content == (ROOT / file).read_bytes()
    assert r.headers["content-encoding"] == "gzip" and int(r.headers["content-length"]) < len(r.content) / 1.5
    assert r.headers["cache-control"] == "no-cache"  # kept, but always asks whether it changed
    again = client.get(url, headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and again.content == b""
    assert client.get(url, headers={"If-None-Match": '"something-else"'}).status_code == 200
    plain = client.get(url, headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.content == r.content


def test_an_updated_page_file_is_sent_again(client, tmp_path):
    from types import SimpleNamespace

    f = tmp_path / "x.js"
    f.write_text("one")
    req = lambda tag="": SimpleNamespace(headers={"if-none-match": tag})  # noqa: E731
    tag = web.page_file(req(), f, "text/javascript").headers["etag"]
    assert web.page_file(req(tag), f, "text/javascript").status_code == 304
    f.write_text("changed")
    r = web.page_file(req(tag), f, "text/javascript")
    assert r.status_code == 200 and r.body == b"changed"


def test_data_and_sign_in_are_never_stored(client):
    db.create_user("web@shelfie.local", "a-test-password", "admin")
    signed = client.post("/auth/v1/token?grant_type=password", json={"email": "web@shelfie.local", "password": "a-test-password"})
    assert signed.status_code == 200
    for r in (signed, client.get("/rest/v1/equipment?select=*"), client.get("/config.js"), client.get(PHOTO + "missing.jpg")):
        assert r.headers["cache-control"] == "no-store"
    assert "content-encoding" not in signed.headers


def test_long_data_is_compressed(client):
    c = db.conn()
    c.execute("DELETE FROM equipment")
    for i in range(60):
        c.execute("INSERT INTO equipment (id,name) VALUES (?,?)", (f"w{i}", f"Camera {i}"))
    r = client.get("/rest/v1/equipment?select=*")
    assert r.headers["content-encoding"] == "gzip" and len(r.json()) == 60
    c.execute("DELETE FROM equipment")


def test_lists_get_a_small_photo_and_the_full_one_is_untouched(client):
    f = save("equipment/big.jpg")
    before = f.read_bytes()
    small = client.get(PHOTO + "equipment/big.jpg?w=640")
    assert max(Image.open(io.BytesIO(small.content)).size) == 640 and len(small.content) < len(before) / 2
    assert "immutable" in small.headers["cache-control"]
    assert client.get(PHOTO + "equipment/big.jpg").content == before == f.read_bytes()
    assert client.get(PHOTO + "equipment/big.jpg?w=641").content == before  # only one size is made
    assert client.get(PHOTO + "equipment/none.jpg?w=640").status_code == 404


def test_small_photo_is_the_right_way_up(client):
    exif = Image.Exif()
    exif[0x0112] = 6  # held upright
    save("equipment/up.jpg", exif=exif)
    assert Image.open(io.BytesIO(client.get(PHOTO + "equipment/up.jpg?w=640").content)).size == (480, 640)


def test_photos_that_gain_nothing_are_sent_as_they_are(client):
    for name, kw in {"tiny.jpg": {"size": (300, 200)}, "clear.png": {"mode": "RGBA", "fmt": "PNG"}}.items():
        f = save("equipment/" + name, **kw)
        assert client.get(PHOTO + f"equipment/{name}?w=640").content == f.read_bytes()
    bad = storage.ROOT / "inventory-photos" / "equipment" / "bad.jpg"
    bad.write_bytes(b"not a photo")
    assert client.get(PHOTO + "equipment/bad.jpg?w=640").content == b"not a photo"
