# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Refuses a Take or Return whose condition photos do not show the gear.

Uses the AI service (when it is on) to look at the photos that were uploaded. Gear the AI has never
seen (no catalogue photo and no enrolment video) cannot be checked and is let through. Turn this off
with SHELFIE_VERIFY_PHOTOS=off.
"""
from __future__ import annotations

from urllib.parse import urlparse

from PIL import Image, ImageOps

from . import db, settings, storage
from .rpc import RpcError

PUBLIC = "/storage/v1/object/public/"
hook = None  # set by app.py to the AI service's verify(images, equipment_ids) when it is running

FIELD = {"checkout_unit": "p_checkout_photo_url", "request_take": "p_checkout_photo_url", "return_unit": "p_return_photo_url"}


def _load(urls_text: str) -> list[Image.Image]:
    images = []
    for url in [u for u in str(urls_text or "").split() if u][:8]:
        path = urlparse(url).path
        if not path.startswith(PUBLIC):
            raise RpcError("Photos must be taken in the app so they can be checked.")
        bucket, _, rel = path[len(PUBLIC):].partition("/")
        try:
            target = storage._path(bucket, rel)
            img = ImageOps.exif_transpose(Image.open(target)).convert("RGB")
        except Exception:
            raise RpcError("One of the photos could not be read. Please take it again.")
        img.thumbnail((1600, 1600))
        images.append(img)
    return images


def check(fn: str, body: dict) -> None:
    """Raises RpcError when a condition photo does not show the gear being taken or returned."""
    if hook is None or not settings.VERIFY_PHOTOS or fn not in FIELD:
        return
    unit_ids = (body.get("p_unit_ids") or [])[:30] if fn == "request_take" else [body.get("p_unit_id")]
    rows = [db.conn().execute("SELECT equipment_id FROM equipment_units WHERE id=?", (i,)).fetchone() for i in unit_ids]
    eids = list(dict.fromkeys(r["equipment_id"] for r in rows if r))
    urls = body.get(FIELD[fn])
    if not eids or len(str(urls or "").strip()) < 10:
        return  # the normal checks will explain what is missing
    images = _load(urls)
    result = hook(images, eids)
    for eid in (e for e in eids if result.get(e) is False):
        name = (db.conn().execute("SELECT name FROM equipment WHERE id=?", (eid,)).fetchone() or {"name": "the gear"})["name"]
        verb = "returning" if fn == "return_unit" else "taking"
        raise RpcError(f"We can't see {name} in your photo. Take a photo of the gear you are {verb}, with it clearly in view.")
