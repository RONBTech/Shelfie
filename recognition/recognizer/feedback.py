# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Collect corrected examples so recognition can be evaluated (and improved) on real data later.

Layout:  <FEEDBACK_DIR>/<YYYY-MM-DD>/<id>.jpg  +  <id>.json
The JSON holds what the AI predicted and what the user finally confirmed. No names or personal data.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

MAX_JSON_CHARS = 20_000


def save_feedback(root: str, image_bytes: bytes, payload: dict) -> str:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    folder = Path(root) / day
    folder.mkdir(parents=True, exist_ok=True)
    fid = uuid.uuid4().hex[:16]
    text = json.dumps(payload, ensure_ascii=False)
    if len(text) > MAX_JSON_CHARS:
        raise ValueError("feedback payload too large")
    (folder / f"{fid}.jpg").write_bytes(image_bytes)
    (folder / f"{fid}.json").write_text(
        json.dumps({"id": fid, "saved_at": datetime.now(timezone.utc).isoformat(), **payload}, ensure_ascii=False, indent=1)
    )
    return fid
