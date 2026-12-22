# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""All configuration comes from environment variables (the installer writes them to ../shelfie.env)."""
from __future__ import annotations

import os
from pathlib import Path

NAME = os.getenv("SHELFIE_NAME", "Shelfie").strip() or "Shelfie"
ID_DOMAIN = os.getenv("SHELFIE_ID_DOMAIN", "shelfie.local").strip().lower().lstrip("@") or "shelfie.local"
PORT = int(os.getenv("SHELFIE_PORT", os.getenv("LOCAL_PORT", "8000")))
ADMIN_ID = os.getenv("ADMIN_ID", "admin").strip().lower() or "admin"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
AI = os.getenv("SHELFIE_AI", "auto").lower()  # on | off | auto (on when the AI packages are installed)
VERIFY_PHOTOS = os.getenv("SHELFIE_VERIFY_PHOTOS", "on").lower() != "off"  # condition photos must show the gear (needs the AI)
PUSH = os.getenv("SHELFIE_PUSH", "on").lower() != "off"  # late-gear push notifications
PUSH_CONTACT = os.getenv("SHELFIE_PUSH_CONTACT", "https://github.com/RONBTech/shelfie")  # who push services may contact about this server
REMIND_EVERY_HOURS = float(os.getenv("SHELFIE_REMIND_EVERY_HOURS", "6"))  # repeat "still late" this often
REMIND_MAX = int(os.getenv("SHELFIE_REMIND_MAX", "8"))  # ... at most this many times per item
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("SHELFIE_ALLOWED_ORIGINS", "").split(",") if o.strip()]


def admin_email(admin_id: str | None = None) -> str:
    i = (admin_id or ADMIN_ID).strip().lower()
    return i if "@" in i else f"{i}@{ID_DOMAIN}"


def ai_enabled() -> bool:
    if AI == "off":
        return False
    if AI == "on":
        return True
    try:
        import numpy, torch, transformers  # noqa: F401
        return True
    except Exception:
        return False


ROOT = Path(__file__).resolve().parents[2]
