# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Admin approval for taking gear: one switch for everything, requests, and a log nobody can edit.

While the switch is on, a borrower's Take becomes a request that holds the gear. An admin approves it (the gear is then
recorded as taken) or declines it. Admins who are signed in take gear directly; that is logged as approved by themselves.
Every request, answer and change of the switch stays in the log, with item names copied in so deleting gear can't blank it.
"""
from __future__ import annotations

import secrets
import threading
from datetime import datetime, timezone

from . import auth, db, settings
from .rpc import FUNCTIONS, RpcError, record_checkout, take_details

ADMIN = {"main_admin", "admin"}
MANAGER = ADMIN | {"manager"}
LOG_LIMIT = 200


def ensure_tables() -> None:
    c = db.conn()
    c.execute(
        "CREATE TABLE IF NOT EXISTS take_requests (id TEXT PRIMARY KEY, token TEXT, borrower_name TEXT, requester_user_id TEXT, requester_email TEXT, "
        "purpose TEXT, expected_return_at TEXT, checkout_condition TEXT, checkout_notes TEXT, checkout_photo_url TEXT, "
        "status TEXT, requested_at TEXT, decided_at TEXT, decided_by TEXT, decision_note TEXT)"  # pending | approved | declined | cancelled
    )
    c.execute("CREATE TABLE IF NOT EXISTS take_request_units (request_id TEXT, unit_id TEXT, label TEXT, checkout_id TEXT, PRIMARY KEY (request_id, unit_id))")
    # the switch: the newest row is the current setting, the older ones are its history
    c.execute("CREATE TABLE IF NOT EXISTS approval_switch (id INTEGER PRIMARY KEY AUTOINCREMENT, required INTEGER, changed_by TEXT, changed_at TEXT)")


def required() -> bool:
    row = db.conn().execute("SELECT required FROM approval_switch ORDER BY id DESC LIMIT 1").fetchone()
    return bool(row and row["required"])


def _label(unit) -> str:
    c = db.conn()
    eq = c.execute("SELECT name FROM equipment WHERE id=?", (unit["equipment_id"],)).fetchone()
    many = c.execute("SELECT COUNT(*) n FROM equipment_units WHERE equipment_id=?", (unit["equipment_id"],)).fetchone()["n"] > 1
    name = eq["name"] if eq else "Gear"
    return f"{name} {unit['unit_label'] or ''}".strip() if many else name


def _units(request_id: str):
    return db.conn().execute("SELECT * FROM take_request_units WHERE request_id=? ORDER BY label", (request_id,)).fetchall()


def _check_free(unit) -> None:
    """The unit is in the office and nobody else is waiting for it."""
    if unit["status"] != "available":
        raise RpcError(f"{_label(unit)} is currently {unit['status'].replace('_', ' ')} and cannot be taken.")
    held = db.conn().execute(
        "SELECT r.borrower_name FROM take_request_units u JOIN take_requests r ON r.id=u.request_id WHERE u.unit_id=? AND r.status='pending'", (unit["id"],)
    ).fetchone()
    if held:
        raise RpcError(f"{_label(unit)} was already requested by {held['borrower_name']} and is waiting for an admin.")


def _insert(details: dict, units, request, status: str) -> tuple[str, str]:
    c, u = db.conn(), auth.current_user(request)
    rid, token, now = db.new_id(), secrets.token_hex(16), db.now_iso()
    done = status == "approved"  # only an admin taking gear themselves
    c.execute(
        "INSERT INTO take_requests (id,token,borrower_name,requester_user_id,requester_email,purpose,expected_return_at,checkout_condition,checkout_notes,"
        "checkout_photo_url,status,requested_at,decided_at,decided_by,decision_note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'')",
        (rid, token, details["name"], u["sub"] if u else None, (u or {}).get("email"), details["purpose"], details["expected"], details["condition"], details["notes"],
         details["photo"], status, now, now if done else None, u["email"] if done and u else None),
    )
    c.executemany("INSERT INTO take_request_units (request_id,unit_id,label) VALUES (?,?,?)", [(rid, x["id"], _label(x)) for x in units])
    return rid, token


# ---------- used by checkout_unit ----------
def guard_take(unit, request) -> None:
    _check_free(unit)
    if required() and auth.role_of(request) not in ADMIN:
        raise RpcError("An admin has to approve this first. Reload the page and send a request.")


def log_direct_take(details: dict, unit, checkout_id: str, request) -> None:
    """An admin took gear while approval is on: keep the log complete."""
    if required():
        rid, _ = _insert(details, [unit], request, "approved")
        db.conn().execute("UPDATE take_request_units SET checkout_id=? WHERE request_id=?", (checkout_id, rid))


# ---------- called by the website ----------
def set_take_approval(b, request):
    if auth.role_of(request) not in ADMIN:
        raise RpcError("Only an admin can change this.", 403, "42501")
    on = b.get("p_required") is True
    if on != required():
        db.conn().execute("INSERT INTO approval_switch (required,changed_by,changed_at) VALUES (?,?,?)", (int(on), auth.current_user(request)["email"], db.now_iso()))
    return {"required": on}


def request_take(b, request):
    c = db.conn()
    if not required():
        raise RpcError("Approval was just switched off. Reload the page and take the gear directly.")
    ids = sorted({str(i) for i in (b.get("p_unit_ids") or [])})
    if not ids or len(ids) > 30:
        raise RpcError("Pick 1 to 30 items.")
    units = [c.execute("SELECT * FROM equipment_units WHERE id=?", (i,)).fetchone() for i in ids]
    if None in units:
        raise RpcError("One of the selected items no longer exists.")
    details = take_details(b)
    if not details["expected"] or details["expected"] <= db.now_iso():
        raise RpcError("Set a return time in the future.")
    for x in units:
        _check_free(x)
    rid, token = _insert(details, units, request, "pending")
    _notify("request", rid)
    return {"id": rid, "token": token}


def decide_take_request(b, request):
    if auth.role_of(request) not in ADMIN:
        raise RpcError("Only an admin can approve or decline.", 403, "42501")
    c, admin = db.conn(), auth.current_user(request)
    r = c.execute("SELECT * FROM take_requests WHERE id=?", (b.get("p_request_id"),)).fetchone()
    if not r:
        raise RpcError("Request not found.")
    if r["status"] != "pending":
        raise RpcError(f"This request was already {r['status']}.")
    approve = b.get("p_approve") is True
    now = db.now_iso()
    if approve:
        if r["expected_return_at"] <= now:
            raise RpcError("The return time in this request has already passed. Decline it and ask for a new one.")
        found = []
        for ru in _units(r["id"]):  # check every item before recording any
            unit = c.execute("SELECT * FROM equipment_units WHERE id=?", (ru["unit_id"],)).fetchone()
            if not unit:
                raise RpcError(f"{ru['label']} no longer exists. Decline this request.")
            if unit["status"] != "available":
                raise RpcError(f"{ru['label']} is currently {unit['status'].replace('_', ' ')}. Decline this request, or make it available first.")
            found.append(unit)
        details = dict(name=r["borrower_name"], email=r["requester_email"] or "", phone="", purpose=r["purpose"], expected=r["expected_return_at"],
                       condition=r["checkout_condition"], notes=r["checkout_notes"], photo=r["checkout_photo_url"])
        for unit in found:
            cid = record_checkout(unit, details, r["requester_user_id"])
            c.execute("UPDATE take_request_units SET checkout_id=? WHERE request_id=? AND unit_id=?", (cid, r["id"], unit["id"]))
    c.execute("UPDATE take_requests SET status=?, decided_at=?, decided_by=?, decision_note=? WHERE id=?",
              ("approved" if approve else "declined", now, admin["email"], str(b.get("p_note") or "").strip()[:300], r["id"]))
    _notify("decision", r["id"])
    return {"status": "approved" if approve else "declined"}


def cancel_take_request(b, request):
    c = db.conn()
    r = c.execute("SELECT * FROM take_requests WHERE id=?", (b.get("p_request_id"),)).fetchone()
    if not r or not secrets.compare_digest(str(b.get("p_token") or ""), r["token"]):
        raise RpcError("Only the person who sent this request can cancel it.")
    if r["status"] != "pending":
        raise RpcError(f"This request was already {r['status']}.")
    c.execute("UPDATE take_requests SET status='cancelled', decided_at=? WHERE id=?", (db.now_iso(), r["id"]))
    return None


def take_approvals(b, request):
    """The switch, who is waiting for what, this phone's own requests (p_mine: {id: token}) and, for managers and admins, the log."""
    c = db.conn()
    out = {"required": required(), "waiting": [], "mine": [], "requests": [], "changes": []}
    for r in c.execute("SELECT * FROM take_requests WHERE status='pending' ORDER BY requested_at").fetchall():
        out["waiting"].append({"id": r["id"], "borrower_name": r["borrower_name"], "requested_at": r["requested_at"], "unit_ids": [u["unit_id"] for u in _units(r["id"])]})
    mine = b.get("p_mine")
    for rid, token in list(mine.items())[-30:] if isinstance(mine, dict) else []:
        r = c.execute("SELECT * FROM take_requests WHERE id=?", (rid,)).fetchone()
        if r and secrets.compare_digest(str(token), r["token"]):
            out["mine"].append({k: r[k] for k in ("id", "status", "requested_at", "decided_at", "decision_note", "expected_return_at")} | {"items": [u["label"] for u in _units(rid)]})
    if auth.role_of(request) in MANAGER:
        rows = c.execute("SELECT * FROM take_requests ORDER BY status='pending' DESC, requested_at DESC LIMIT ?", (LOG_LIMIT,)).fetchall()
        out["requests"] = [{k: r[k] for k in r.keys() if k not in ("token", "requester_user_id")}
                           | {"items": [u["label"] for u in _units(r["id"])], "unit_ids": [u["unit_id"] for u in _units(r["id"])]} for r in rows]
        out["changes"] = [{"required": bool(x["required"]), "changed_by": x["changed_by"], "changed_at": x["changed_at"]}
                          for x in c.execute("SELECT * FROM approval_switch ORDER BY id DESC LIMIT 50").fetchall()]
    return out


def _notify(kind: str, request_id: str) -> None:
    """Off the request: sending talks to the phone makers' servers, which can be slow."""
    if settings.PUSH:
        from . import push

        fn = push.notify_request if kind == "request" else push.notify_decision
        threading.Thread(target=fn, args=(request_id,), daemon=True).start()


FUNCTIONS.update({f.__name__: f for f in (set_take_approval, request_take, decide_take_request, cancel_take_request, take_approvals)})
