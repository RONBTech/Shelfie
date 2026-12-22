# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""The database functions the website calls (checkout_unit, return_unit, bookings, ...)."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Request

from . import auth, db


class RpcError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "P0001"):
        self.message, self.status, self.code = message, status, code


def stated_condition(b, key: str, verb: str) -> str:
    """The condition in the person's own words, as they confirmed it when taking or returning."""
    text = " ".join(str(b.get(key) or "").split())
    if len(text) < 2:
        raise RpcError(f"Please describe the condition of the gear you are {verb}.")
    if len(text) > 300:
        raise RpcError("Please keep the condition under 300 characters.")
    return text


def _row(table: str, row):
    return db.to_json_row(table, row, hide=False)


def get_my_role(body, request):
    return auth.role_of(request)


def take_details(b) -> dict:
    """The checked fields of the Take form (used for taking gear, and for asking to)."""
    name = (b.get("p_borrower_name") or "").strip()
    if len(name) < 2:
        raise RpcError("Full name is required.")
    photo = (b.get("p_checkout_photo_url") or "").strip()
    if len(photo) < 10:
        raise RpcError("A condition photo is required when taking equipment.")
    condition = stated_condition(b, "p_checkout_condition", "taking")
    return dict(name=name, email=(b.get("p_borrower_email") or "").lower(), phone=b.get("p_borrower_phone") or "", purpose=(b.get("p_purpose") or "").strip(),
                expected=db.norm_ts(b.get("p_expected_return_at")), condition=condition, notes=(b.get("p_checkout_notes") or "").strip(), photo=photo)


def record_checkout(unit, d: dict, user_id: str | None) -> str:
    c, cid, ts = db.conn(), db.new_id(), db.now_iso()
    c.execute(
        "INSERT INTO checkouts (id,unit_id,equipment_id,borrower_user_id,borrower_name,borrower_email,borrower_phone,purpose,expected_return_at,"
        "checkout_condition,checkout_notes,checkout_photo_url,checked_out_at,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, unit["id"], unit["equipment_id"], user_id, d["name"], d["email"], d["phone"], d["purpose"], d["expected"], d["condition"], d["notes"], d["photo"], ts, ts),
    )
    # the unit's own condition (Excellent/Good/Fair/Damaged) is set by admins; what people write is kept on the record
    c.execute("UPDATE equipment_units SET status='checked_out', active_checkout_id=?, updated_at=? WHERE id=?", (cid, ts, unit["id"]))
    return cid


def checkout_unit(b, request):
    from . import approvals

    c = db.conn()
    unit = c.execute("SELECT * FROM equipment_units WHERE id=?", (b.get("p_unit_id"),)).fetchone()
    if not unit:
        raise RpcError("Equipment unit not found.")
    approvals.guard_take(unit, request)
    d, u = take_details(b), auth.current_user(request) or {}
    d["email"] = d["email"] or (u.get("email") or "").lower()
    cid = record_checkout(unit, d, u.get("sub"))
    approvals.log_direct_take(d, unit, cid, request)
    return _row("checkouts", c.execute("SELECT * FROM checkouts WHERE id=?", (cid,)).fetchone())


def return_unit(b, request):
    c = db.conn()
    unit = c.execute("SELECT * FROM equipment_units WHERE id=?", (b.get("p_unit_id"),)).fetchone()
    if not unit or not unit["active_checkout_id"]:
        raise RpcError("This unit is not checked out.")
    if len((b.get("p_return_photo_url") or "").strip()) < 10:
        raise RpcError("A condition photo is required when returning equipment.")
    cond = stated_condition(b, "p_return_condition", "returning")
    u = auth.current_user(request)
    ts = db.now_iso()
    c.execute(
        "UPDATE checkouts SET returned_at=?, returned_by_user_id=?, returned_by_email=?, returned_by_name=?, return_condition=?, return_notes=?, return_photo_url=? WHERE id=?",
        (ts, u["sub"] if u else None, (u or {}).get("email"), (b.get("p_returned_by_name") or "").strip(), cond, (b.get("p_return_notes") or "").strip(), b["p_return_photo_url"].strip(), unit["active_checkout_id"]),
    )
    c.execute("UPDATE equipment_units SET status=?, active_checkout_id=NULL, updated_at=? WHERE id=?",
              ("maintenance" if b.get("p_mark_maintenance") else "available", ts, unit["id"]))
    return _row("checkouts", c.execute("SELECT * FROM checkouts WHERE id=?", (unit["active_checkout_id"],)).fetchone())


def create_booking(b, request):
    c = db.conn()
    ids = sorted(set(b.get("p_unit_ids") or []))
    if not ids:
        raise RpcError("Pick at least one item to book.")
    if len(ids) > 30:
        raise RpcError("You can book at most 30 items at once.")
    name = (b.get("p_borrower_name") or "").strip()
    if len(name) < 2:
        raise RpcError("Your name is required.")
    start, end = db.norm_ts(b.get("p_start_at")), db.norm_ts(b.get("p_end_at"))
    if not start or not end or end <= start:
        raise RpcError("The return time must be after the start time.")
    now = datetime.now(timezone.utc)
    iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")
    if start < iso(now - timedelta(minutes=10)):
        raise RpcError("The start time is in the past.")
    if start > iso(now + timedelta(days=90)) or datetime.fromisoformat(end) - datetime.fromisoformat(start) > timedelta(days=30):
        raise RpcError("Bookings can start up to 90 days ahead and last up to 30 days.")
    q = ",".join("?" * len(ids))
    units = c.execute(f"SELECT u.*, e.name AS ename FROM equipment_units u JOIN equipment e ON e.id=u.equipment_id WHERE u.id IN ({q})", ids).fetchall()
    if len(units) != len(ids):
        raise RpcError("One of the selected items no longer exists.")
    label = lambda u: f"{u['ename']} {u['unit_label']}"
    for u in units:
        if u["status"] == "maintenance":
            raise RpcError(f"{label(u)} needs repair and cannot be booked.")
    clash = c.execute(
        f"SELECT bu.unit_id FROM booking_units bu JOIN bookings b ON b.id=bu.booking_id AND b.status='active' WHERE bu.unit_id IN ({q}) AND b.start_at < ? AND b.end_at > ? LIMIT 1",
        [*ids, end, start]).fetchone()
    if clash:
        raise RpcError(f"{label(next(u for u in units if u['id'] == clash['unit_id']))} is already booked for part of that time.")
    out = c.execute(
        f"SELECT unit_id FROM checkouts WHERE unit_id IN ({q}) AND returned_at IS NULL AND (expected_return_at IS NULL OR expected_return_at > ?) LIMIT 1", [*ids, start]).fetchone()
    if out:
        raise RpcError(f"{label(next(u for u in units if u['id'] == out['unit_id']))} is taken out and not due back before that time.")
    bid, token = db.new_id(), secrets.token_hex(16)
    c.execute("INSERT INTO bookings (id,borrower_name,purpose,start_at,end_at,status,cancel_token,created_at) VALUES (?,?,?,?,?,'active',?,?)",
              (bid, name, (b.get("p_purpose") or "").strip(), start, end, token, db.now_iso()))
    c.executemany("INSERT INTO booking_units VALUES (?,?)", [(bid, i) for i in ids])
    return {"id": bid, "cancel_token": token}


def cancel_booking(b, request):
    c = db.conn()
    bk = c.execute("SELECT * FROM bookings WHERE id=?", (b.get("p_booking_id"),)).fetchone()
    if not bk:
        raise RpcError("Booking not found.")
    if not ((b.get("p_token") and b["p_token"] == bk["cancel_token"]) or auth.role_of(request) in ("main_admin", "admin", "manager")):
        raise RpcError("Only the person who booked, or a Manager/Admin, can cancel this booking.")
    c.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (bk["id"],))
    return None


def admin_set_member_password(b, request):
    if auth.role_of(request) not in ("main_admin", "admin"):
        raise RpcError("Not allowed.", 403, "42501")
    email, pw = (b.get("p_email") or "").strip().lower(), b.get("p_password") or ""
    if len(pw) < 6:
        raise RpcError("Password must be at least 6 characters.")
    c, salt = db.conn(), secrets.token_hex(8)
    row = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    if row:
        c.execute("UPDATE users SET salt=?, pw_hash=? WHERE id=?", (salt, auth.hash_password(pw, salt), row["id"]))
    else:
        c.execute("INSERT INTO users VALUES (?,?,?,?,?)", (db.new_id(), email, salt, auth.hash_password(pw, salt), db.now_iso()))
    return None


FUNCTIONS = {f.__name__: f for f in (get_my_role, checkout_unit, return_unit, create_booking, cancel_booking, admin_set_member_password)}


def call(name: str, body: dict, request: Request):
    with db._lock:
        return FUNCTIONS[name](body, request)
