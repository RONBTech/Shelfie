# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Sends the website and photos cheaply: compressed, and only again when they changed.

- Page files (html, js, css): the browser keeps them but asks each time whether they changed. If not, the answer is an empty 304.
- Photos: a photo never changes once saved, so the browser keeps it. Lists ask for a small copy (?w=640).
- Everything else (stock, loans, sign-in) is never stored by the browser: see the no-store default in app.py.
"""
from __future__ import annotations

import gzip
import hashlib
import os
import threading
from pathlib import Path

from fastapi import Request
from fastapi.responses import Response
from PIL import Image, ImageOps
from starlette.middleware.gzip import GZipMiddleware

FOREVER = "public, max-age=31536000, immutable"
SMALL = 640  # the only size on offer, so nobody can make the server produce endless copies
_files: dict[Path, tuple] = {}
_making = threading.Lock()


def _read(path: Path) -> tuple[str, bytes, bytes]:
    """(etag, content, compressed content), read again only when the file changes."""
    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _files.get(path)
    if hit is None or hit[0] != stamp:
        data = path.read_bytes()
        # weak ("W/"): the compressed and plain versions count as the same thing
        hit = (stamp, f'W/"{hashlib.sha256(data).hexdigest()[:20]}"', data, gzip.compress(data, 9, mtime=0))
        _files[path] = hit
    return hit[1:]


def page_file(request: Request, path: Path, media_type: str) -> Response:
    etag, data, packed = _read(path)
    headers = {"ETag": etag, "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    known = [t.strip().removeprefix("W/") for t in request.headers.get("if-none-match", "").split(",")]
    if etag.removeprefix("W/") in known:
        return Response(status_code=304, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", ""):
        return Response(packed, media_type=media_type, headers={**headers, "Content-Encoding": "gzip"})
    return Response(data, media_type=media_type, headers=headers)


def small_copy(photo: Path, copy: Path) -> Path:
    """A 640 px copy of a photo, made once. The photo itself when a copy would not help or can't be made."""
    if copy.is_file():
        return copy
    try:
        with _making, Image.open(photo) as im:  # one at a time: a full page of new photos must not use up the memory
            if copy.is_file():
                return copy
            if max(im.size) <= SMALL or im.mode in ("RGBA", "LA", "P"):
                return photo
            im.draft("RGB", (SMALL, SMALL))  # JPEG: decode at a reduced size, much faster
            out = ImageOps.exif_transpose(im).convert("RGB")
            out.thumbnail((SMALL, SMALL))
            copy.parent.mkdir(parents=True, exist_ok=True)
            tmp = copy.with_name(copy.name + ".part")
            out.save(tmp, "JPEG", quality=80, optimize=True, progressive=True)
            os.replace(tmp, copy)
            return copy
    except Exception:  # unreadable or disk full: the full photo still works
        return photo


class CompressData:
    """Compresses the database API's answers. Sign-in answers are left alone (secrets and compression don't mix)."""

    def __init__(self, app):
        self.app = app
        self.packed = GZipMiddleware(app, minimum_size=1000, compresslevel=5)

    async def __call__(self, scope, receive, send):
        inner = self.packed if scope["type"] == "http" and scope["path"].startswith("/rest/v1/") else self.app
        await inner(scope, receive, send)
