# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
from __future__ import annotations

import mimetypes
import re
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from . import auth, db, web

router = APIRouter(prefix="/storage/v1/object")
ROOT = db.DATA / "storage"
SMALL = db.DATA / "thumbs"  # small copies for lists; safe to delete, they are made again
SAFE = re.compile(r"^[A-Za-z0-9._\-/]+$")


def _path(bucket: str, path: str):
    if not SAFE.match(bucket) or not SAFE.match(path) or ".." in path or ".." in bucket:
        raise HTTPException(400, "bad path")
    return ROOT / bucket / path


@router.post("/{bucket}/{path:path}")
async def upload(bucket: str, path: str, request: Request):
    target = _path(bucket, path)
    form = await request.form()
    blob = next((v for v in form.values() if hasattr(v, "read")), None)
    if blob is None:
        raise HTTPException(400, "no file")
    data = await blob.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "file too large")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(target, "xb") as f:  # never replace an existing file: photos are evidence of condition
            f.write(data)
    except FileExistsError:
        raise HTTPException(409, "a file already exists at that path") from None
    return JSONResponse({"Key": f"{bucket}/{path}", "Id": str(uuid.uuid4())})


@router.get("/public/{bucket}/{path:path}")
def public(bucket: str, path: str, w: int = 0):
    target = _path(bucket, path)
    if not target.is_file():
        raise HTTPException(404, "not found")
    if w == web.SMALL:
        small = web.small_copy(target, SMALL / bucket / f"{path}.jpg")
        if small != target:
            return FileResponse(small, media_type="image/jpeg", headers={"Cache-Control": web.FOREVER})
    # saved photos are never replaced (see upload), so a browser can keep them
    return FileResponse(target, media_type=mimetypes.guess_type(str(target))[0] or "application/octet-stream", headers={"Cache-Control": web.FOREVER})
