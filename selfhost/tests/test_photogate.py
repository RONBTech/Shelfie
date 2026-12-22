# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
import os
import sys
import tempfile

os.environ["SHELFIE_DATA"] = tempfile.mkdtemp()
os.environ["SHELFIE_AI"] = "off"
os.environ["SHELFIE_PUSH"] = "off"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest  # noqa: E402
from PIL import Image  # noqa: E402

from devserver import db, photogate, settings, storage  # noqa: E402
from devserver.rpc import RpcError  # noqa: E402


@pytest.fixture()
def unit():
    c = db.conn()
    c.execute("INSERT OR REPLACE INTO equipment (id,name) VALUES ('e1','Sony FX3')")
    c.execute("INSERT OR REPLACE INTO equipment_units (id,equipment_id,status) VALUES ('u1','e1','available')")
    d = storage.ROOT / "inventory-photos" / "checkouts"
    d.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), "gray").save(d / "p.jpg")
    yield "https://shelfie.example/storage/v1/object/public/inventory-photos/checkouts/p.jpg"
    photogate.hook = None


def body(url, field="p_checkout_photo_url"):
    return {"p_unit_id": "u1", field: url}


def test_take_is_refused_when_the_photo_does_not_show_the_gear(unit):
    photogate.hook = lambda images, ids: {ids[0]: False}
    with pytest.raises(RpcError) as e:
        photogate.check("checkout_unit", body(unit))
    assert "Sony FX3" in e.value.message and "taking" in e.value.message
    with pytest.raises(RpcError) as e:
        photogate.check("return_unit", body(unit, "p_return_photo_url"))
    assert "returning" in e.value.message


def test_accepted_when_seen_or_when_the_gear_has_never_been_registered_with_the_ai(unit):
    for answer in (True, None):
        photogate.hook = lambda images, ids, a=answer: {ids[0]: a}
        photogate.check("checkout_unit", body(unit))


def test_other_functions_and_a_turned_off_ai_are_not_checked(unit):
    photogate.hook = lambda images, ids: {ids[0]: False}
    photogate.check("create_booking", body(unit))
    photogate.hook = None
    photogate.check("checkout_unit", body(unit))
    settings.VERIFY_PHOTOS = False
    try:
        photogate.hook = lambda images, ids: {ids[0]: False}
        photogate.check("checkout_unit", body(unit))
    finally:
        settings.VERIFY_PHOTOS = True


def test_photos_not_stored_by_this_server_are_refused(unit):
    photogate.hook = lambda images, ids: {ids[0]: True}
    with pytest.raises(RpcError):
        photogate.check("checkout_unit", body("https://elsewhere.example/photo.jpg"))
