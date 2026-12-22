# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
from __future__ import annotations

import os
import re
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.getenv("SHELFIE_DATA", os.getenv("LOCAL_DATA_DIR", Path(__file__).resolve().parent.parent / "data")))
DATA.mkdir(parents=True, exist_ok=True)
(DATA / "storage").mkdir(exist_ok=True)

# column name -> logical type. Anything not listed is text.
SCHEMA: dict[str, dict[str, str]] = {
    "equipment": dict(id="text", name="text", category="text", description="text", photo_url="text", created_by="text", created_at="ts", updated_at="ts"),
    "equipment_units": dict(id="text", equipment_id="text", unit_label="text", serial_number="text", status="text", condition="text", notes="text", active_checkout_id="text", created_at="ts", updated_at="ts"),
    "checkouts": dict(
        id="text", unit_id="text", equipment_id="text", borrower_user_id="text", borrower_name="text", borrower_email="text", borrower_phone="text",
        purpose="text", expected_return_at="ts", checkout_condition="text", checkout_notes="text", checkout_photo_url="text", checked_out_at="ts",
        returned_at="ts", returned_by_user_id="text", returned_by_email="text", returned_by_name="text", return_condition="text", return_notes="text",
        return_photo_url="text", notification_sent_at="ts", created_at="ts",
    ),
    "profiles": dict(id="text", email="text", full_name="text", phone="text", created_at="ts", updated_at="ts"),
    "role_assignments": dict(email="text", role="text", added_by="text", notify_on_take="bool", notification_email="text", created_at="ts", updated_at="ts"),
    "bookings": dict(id="text", borrower_name="text", purpose="text", start_at="ts", end_at="ts", status="text", cancel_token="text", created_at="ts"),
    "booking_units": dict(booking_id="text", unit_id="text"),
}
PRIMARY = {"equipment": "id", "equipment_units": "id", "checkouts": "id", "profiles": "id", "role_assignments": "email", "bookings": "id"}
# columns the public API never returns (like the column-level grant in bookings.sql)
HIDDEN = {"bookings": {"cancel_token"}}
SQLTYPE = {"text": "TEXT", "ts": "TEXT", "bool": "INTEGER"}

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def norm_ts(value):
    """Store every timestamp in one sortable UTC format so string comparison is time comparison."""
    if value in (None, ""):
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return value
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def new_id() -> str:
    return str(uuid.uuid4())


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(DATA / "shelfie.sqlite", check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        init(_conn)
    return _conn


def init(c: sqlite3.Connection) -> None:
    for table, cols in SCHEMA.items():
        pk = PRIMARY.get(table)
        defs = ", ".join(f'"{n}" {SQLTYPE[t]}' + (" PRIMARY KEY" if n == pk else "") for n, t in cols.items())
        c.execute(f'CREATE TABLE IF NOT EXISTS "{table}" ({defs})')
    c.execute("CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT UNIQUE, salt TEXT, pw_hash TEXT, created_at TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS embeddings (id TEXT PRIMARY KEY, equipment_id TEXT, source TEXT, path TEXT, vec BLOB, created_at TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_emb_eq ON embeddings(equipment_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_units_eq ON equipment_units(equipment_id)")


# Photos are saved as "/storage/v1/object/public/..." without the web address in front, so they keep
# working when the address changes (a new tunnel link, a domain, the office IP).
_PHOTO_HOST = re.compile(r"https?://[^\s/]+(?=/storage/v1/object/public/)")
PHOTO_COLUMNS = (("equipment", "photo_url"), ("checkouts", "checkout_photo_url"), ("checkouts", "return_photo_url"), ("take_requests", "checkout_photo_url"))


def local_photo(value):
    return _PHOTO_HOST.sub("", value) if isinstance(value, str) else value


def relative_photo_urls() -> int:
    """One-off fix for photos saved before this: drop the web address from them. Returns rows changed."""
    changed = 0
    with _lock:
        c = conn()
        for table, col in PHOTO_COLUMNS:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                continue
            for r in c.execute(f'SELECT rowid, "{col}" v FROM "{table}" WHERE "{col}" LIKE ?', ("%://%/storage/v1/object/public/%",)).fetchall():
                c.execute(f'UPDATE "{table}" SET "{col}"=? WHERE rowid=?', (local_photo(r["v"]), r["rowid"]))
                changed += 1
    return changed


def to_json_row(table: str, row: sqlite3.Row, hide: bool = True) -> dict:
    out = {}
    for name, typ in SCHEMA[table].items():
        if hide and name in HIDDEN.get(table, ()):
            continue
        v = row[name]
        out[name] = bool(v) if (typ == "bool" and v is not None) else v
    return out


def create_user(email: str, password: str, role: str | None = None, added_by: str = "installer") -> None:
    """Create (or update the password of) a sign-in, optionally giving it a role."""
    from .auth import hash_password

    with _lock:
        c = conn()
        salt = secrets.token_hex(8)
        row = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
        if row:
            c.execute("UPDATE users SET salt=?, pw_hash=? WHERE id=?", (salt, hash_password(password, salt), row["id"]))
        else:
            c.execute("INSERT INTO users VALUES (?,?,?,?,?)", (new_id(), email, salt, hash_password(password, salt), now_iso()))
        if role:
            ts = now_iso()
            c.execute(
                "INSERT INTO role_assignments (email, role, added_by, notify_on_take, notification_email, created_at, updated_at) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(email) DO UPDATE SET role=excluded.role, updated_at=excluded.updated_at",
                (email, role, added_by, 0, "", ts, ts),
            )


def seed_admin() -> str | None:
    """First start with no users: create the main admin from ADMIN_ID / ADMIN_PASSWORD.
    Without ADMIN_PASSWORD a random one is generated and written to data/credentials.txt."""
    from . import settings

    with _lock:
        if conn().execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return None
    pw = settings.ADMIN_PASSWORD
    generated = not pw
    if generated:
        pw = secrets.token_urlsafe(9)
        (DATA / "credentials.txt").write_text(f"Admin sign-in\nID: {settings.ADMIN_ID}\nPassword: {pw}\nChange it after signing in (Admin > Password).\n")
    create_user(settings.admin_email(), pw, "main_admin")
    return pw if generated else ""
