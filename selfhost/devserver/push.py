# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Return reminders as web push notifications (no emails, no accounts).

A phone signs itself up when its owner takes gear (see app.js). A background loop then sends
"due soon", "late" and repeat "still late" notifications until the gear is returned, whether or not
the website is open. Managers can also switch on alerts for their own phone: one per newly late item, and
(admins only) one per request to take gear. A borrower who sent a request is told when it is answered.

Needs HTTPS (browsers only allow push on secure sites) and the `pywebpush` package.
"""
from __future__ import annotations

import base64
import json
import secrets
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from . import auth, db, settings

router = APIRouter(prefix="/push")
MANAGER = {"main_admin", "admin", "manager"}
MAX_SUBSCRIPTIONS = 5000


def ensure_tables() -> None:
    c = db.conn()
    c.execute("CREATE TABLE IF NOT EXISTS push_subs (endpoint TEXT PRIMARY KEY, p256dh TEXT, auth TEXT, manager INTEGER DEFAULT 0, created_at TEXT)")
    c.execute(
        "CREATE TABLE IF NOT EXISTS push_links (endpoint TEXT, checkout_id TEXT, soon_sent INTEGER DEFAULT 0, "
        "last_late_at TEXT, late_count INTEGER DEFAULT 0, PRIMARY KEY (endpoint, checkout_id))"
    )
    c.execute("CREATE TABLE IF NOT EXISTS manager_alerts (checkout_id TEXT PRIMARY KEY, sent_at TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS push_requests (endpoint TEXT, request_id TEXT, PRIMARY KEY (endpoint, request_id))")
    if "email" not in {r["name"] for r in c.execute("PRAGMA table_info(push_subs)")}:  # whose phone it is, for managers
        c.execute("ALTER TABLE push_subs ADD COLUMN email TEXT")


# ---------- keys ----------
def _key_path() -> Path:
    return db.DATA / "vapid_private.pem"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def public_key() -> str:
    """The application server key the browser needs, created on first use and kept in data/."""
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid

    path = _key_path()
    v = Vapid()
    if path.exists():
        v = Vapid.from_file(str(path))
    else:
        v.generate_keys()
        v.save_key(str(path))
        path.chmod(0o600)
    raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64url(raw)


# ---------- sending ----------
class Gone(Exception):
    """The phone's subscription no longer exists (app removed, permission revoked)."""


def send_webpush(sub: dict, payload: dict) -> None:
    from pywebpush import WebPushException, webpush

    try:
        webpush(
            subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
            data=json.dumps(payload),
            vapid_private_key=str(_key_path()),
            vapid_claims={"sub": settings.PUSH_CONTACT},
            ttl=12 * 3600,
        )
    except WebPushException as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        if code in (404, 410):
            raise Gone() from e
        raise


# ---------- what to say, and to whom ----------
def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _human(delta: timedelta) -> str:
    mins = max(1, round(abs(delta).total_seconds() / 60))
    if mins < 90:
        return f"{mins} min"
    hours = round(mins / 60)
    return f"{hours} h" if hours < 48 else f"{round(hours / 24)} days"


def _item_text(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{items[0]} +{len(items) - 1} more"


def tick(send=send_webpush, now: datetime | None = None) -> int:
    """One pass of the reminder loop. Returns how many notifications were sent."""
    now = now or datetime.now(timezone.utc)
    c = db.conn()
    sent = 0

    # drop links for gear that came back
    c.execute("DELETE FROM push_links WHERE checkout_id IN (SELECT id FROM checkouts WHERE returned_at IS NOT NULL)")

    rows = c.execute(
        "SELECT l.endpoint, l.checkout_id, l.soon_sent, l.last_late_at, l.late_count, k.expected_return_at, e.name "
        "FROM push_links l JOIN checkouts k ON k.id = l.checkout_id JOIN equipment e ON e.id = k.equipment_id "
        "WHERE k.returned_at IS NULL AND k.expected_return_at IS NOT NULL"
    ).fetchall()

    # per phone, group what is due: one notification each, not one per item
    plan: dict[str, dict[str, list]] = defaultdict(lambda: {"soon": [], "late": []})
    for r in rows:
        due = _parse(r["expected_return_at"])
        if now < due:
            if not r["soon_sent"] and due - now <= timedelta(hours=1):
                plan[r["endpoint"]]["soon"].append(r)
        else:
            last = _parse(r["last_late_at"]) if r["last_late_at"] else None
            if r["late_count"] < settings.REMIND_MAX and (last is None or now - last >= timedelta(hours=settings.REMIND_EVERY_HOURS)):
                plan[r["endpoint"]]["late"].append(r)

    for endpoint, kinds in plan.items():
        sub = c.execute("SELECT * FROM push_subs WHERE endpoint=?", (endpoint,)).fetchone()
        if not sub:
            continue
        messages = []
        if kinds["soon"]:
            names = [r["name"] for r in kinds["soon"]]
            soonest = min(_parse(r["expected_return_at"]) for r in kinds["soon"])
            messages.append(("soon", kinds["soon"], {"title": f"Return {_item_text(names)} soon", "body": f"Due in {_human(soonest - now)}."}))
        if kinds["late"]:
            names = [r["name"] for r in kinds["late"]]
            oldest = min(_parse(r["expected_return_at"]) for r in kinds["late"])
            messages.append(("late", kinds["late"], {"title": f"{_item_text(names)} is late", "body": f"Please bring it back. It was due {_human(now - oldest)} ago."}))
        for kind, items, payload in messages:
            payload = {**payload, "tag": f"{kind}-{endpoint[-16:]}", "url": "/#taken"}
            try:
                send(dict(sub), payload)
            except Gone:
                c.execute("DELETE FROM push_subs WHERE endpoint=?", (endpoint,))
                c.execute("DELETE FROM push_links WHERE endpoint=?", (endpoint,))
                break
            except Exception as e:  # network trouble: try again next minute
                print(f"push to a phone failed: {type(e).__name__}")
                continue
            sent += 1
            for r in items:
                if kind == "soon":
                    c.execute("UPDATE push_links SET soon_sent=1 WHERE endpoint=? AND checkout_id=?", (endpoint, r["checkout_id"]))
                else:
                    c.execute(
                        "UPDATE push_links SET last_late_at=?, late_count=late_count+1, soon_sent=1 WHERE endpoint=? AND checkout_id=?",
                        (now.isoformat(), endpoint, r["checkout_id"]),
                    )

    sent += _alert_managers(send, now)
    return sent


def _alert_managers(send, now: datetime) -> int:
    c = db.conn()
    managers = c.execute("SELECT * FROM push_subs WHERE manager=1").fetchall()
    if not managers:
        return 0
    late = c.execute(
        "SELECT k.id, k.borrower_name, k.expected_return_at, e.name FROM checkouts k JOIN equipment e ON e.id = k.equipment_id "
        "WHERE k.returned_at IS NULL AND k.expected_return_at IS NOT NULL AND k.expected_return_at < ? "
        "AND k.id NOT IN (SELECT checkout_id FROM manager_alerts)",
        (db.norm_ts(now.isoformat()),),
    ).fetchall()
    sent = 0
    for r in late:
        payload = {
            "title": f"{r['name']} is late",
            "body": f"{r['borrower_name']} was due {_human(now - _parse(r['expected_return_at']))} ago.",
            "tag": f"mgr-{r['id']}",
            "url": "/#taken",
        }
        for m in managers:
            try:
                send(dict(m), payload)
                sent += 1
            except Gone:
                c.execute("DELETE FROM push_subs WHERE endpoint=?", (m["endpoint"],))
            except Exception as e:
                print(f"manager push failed: {type(e).__name__}")
        c.execute("INSERT OR IGNORE INTO manager_alerts (checkout_id, sent_at) VALUES (?,?)", (r["id"], now.isoformat()))
    return sent


# ---------- requests to take gear (see approvals.py) ----------
def _send_all(subs, payload: dict, send) -> int:
    sent = 0
    for s in subs:
        try:
            send(dict(s), payload)
            sent += 1
        except Gone:
            for table in ("push_subs", "push_links", "push_requests"):
                db.conn().execute(f"DELETE FROM {table} WHERE endpoint=?", (s["endpoint"],))
        except Exception as e:
            print(f"push failed: {type(e).__name__}")
    return sent


def _request(request_id: str):
    c = db.conn()
    r = c.execute("SELECT * FROM take_requests WHERE id=?", (request_id,)).fetchone()
    return r, c.execute("SELECT * FROM take_request_units WHERE request_id=? ORDER BY label", (request_id,)).fetchall()


def notify_request(request_id: str, send=None) -> int:
    """Someone wants to take gear: tell every admin who switched on alerts."""
    r, units = _request(request_id)
    subs = db.conn().execute("SELECT s.* FROM push_subs s JOIN role_assignments a ON a.email=s.email WHERE s.manager=1 AND a.role IN ('main_admin','admin')").fetchall()
    payload = {"title": f"{r['borrower_name']} wants to take {_item_text([u['label'] for u in units])}", "body": "Tap to approve or decline.", "tag": f"req-{request_id}", "url": "/#requests"}
    return _send_all(subs, payload, send or send_webpush)


def notify_decision(request_id: str, send=None) -> int:
    """Tell the phone that asked. When approved, it also gets the usual return reminders from now on."""
    c = db.conn()
    r, units = _request(request_id)
    subs = c.execute("SELECT s.* FROM push_requests q JOIN push_subs s ON s.endpoint=q.endpoint WHERE q.request_id=?", (request_id,)).fetchall()
    items = _item_text([u["label"] for u in units])
    if r["status"] == "approved":
        for s in subs:
            _link(s["endpoint"], [u["checkout_id"] for u in units])
        payload = {"title": f"Approved: you can take {items}", "body": "We'll remind you when it's due back."}
    else:
        payload = {"title": f"Declined: {items}", "body": r["decision_note"] or "An admin declined your request. Please leave it in place."}
    return _send_all(subs, {**payload, "tag": f"req-{request_id}", "url": "/"}, send or send_webpush)


def _link(endpoint: str, checkout_ids: list[str]) -> int:
    c, linked = db.conn(), 0
    for cid in checkout_ids:
        if c.execute("SELECT 1 FROM checkouts WHERE id=? AND returned_at IS NULL", (cid,)).fetchone():
            c.execute("INSERT OR IGNORE INTO push_links (endpoint, checkout_id) VALUES (?,?)", (endpoint, cid))
            linked += 1
    return linked


def start_loop() -> None:
    """Check every minute, in the background, for as long as the server runs."""

    def run():
        while True:
            try:
                tick()
            except Exception as e:
                print(f"reminder loop error: {type(e).__name__}: {e}")
            time.sleep(60)

    threading.Thread(target=run, name="shelfie-reminders", daemon=True).start()


# ---------- API ----------
def _valid_sub(body: dict) -> dict:
    sub = body.get("subscription") or {}
    keys = sub.get("keys") or {}
    endpoint = str(sub.get("endpoint") or "")
    if not endpoint.startswith("https://") or len(endpoint) > 1000 or not keys.get("p256dh") or not keys.get("auth"):
        raise HTTPException(400, "bad subscription")
    return {"endpoint": endpoint, "p256dh": str(keys["p256dh"]), "auth": str(keys["auth"])}


@router.get("/key")
def key():
    return {"key": public_key()}


def _save(sub: dict, manager: bool | None, email: str | None = None) -> None:
    c = db.conn()
    exists = c.execute("SELECT manager FROM push_subs WHERE endpoint=?", (sub["endpoint"],)).fetchone()
    if not exists:
        if c.execute("SELECT COUNT(*) n FROM push_subs").fetchone()["n"] >= MAX_SUBSCRIPTIONS:
            raise HTTPException(429, "too many subscriptions")
        c.execute("INSERT INTO push_subs (endpoint,p256dh,auth,manager,created_at) VALUES (?,?,?,?,?)",
                  (sub["endpoint"], sub["p256dh"], sub["auth"], 1 if manager else 0, db.now_iso()))
    else:
        c.execute("UPDATE push_subs SET p256dh=?, auth=?, manager=? WHERE endpoint=?",
                  (sub["p256dh"], sub["auth"], int(exists["manager"]) if manager is None else int(manager), sub["endpoint"]))
    if email:
        c.execute("UPDATE push_subs SET email=? WHERE endpoint=?", (email, sub["endpoint"]))


@router.post("/subscribe")
async def subscribe(request: Request):
    """A borrower's phone: remind this phone about these checkouts, or tell it the answer to a request (needs that request's token)."""
    body = await request.json()
    sub = _valid_sub(body)
    ids = [str(i) for i in (body.get("checkout_ids") or [])][:30]
    _save(sub, None)
    linked = _link(sub["endpoint"], ids)
    if body.get("request_id"):
        with db._lock:  # so an admin's answer can't slip in between
            r, units = _request(str(body["request_id"]))
            if r and secrets.compare_digest(str(body.get("request_token") or ""), r["token"]):
                db.conn().execute("INSERT OR IGNORE INTO push_requests (endpoint, request_id) VALUES (?,?)", (sub["endpoint"], r["id"]))
                linked += 1
                if r["status"] == "approved":  # answered before this phone signed up
                    _link(sub["endpoint"], [u["checkout_id"] for u in units])
    return {"ok": True, "linked": linked}


@router.post("/manager")
async def manager(request: Request):
    """A manager's phone: alert it when gear becomes late, and admins about requests (on=false turns it off)."""
    if auth.role_of(request) not in MANAGER:
        raise HTTPException(403, "managers only")
    body = await request.json()
    sub = _valid_sub(body)
    if body.get("on", True):
        _save(sub, True, auth.current_user(request)["email"])
    else:
        db.conn().execute("UPDATE push_subs SET manager=0 WHERE endpoint=?", (sub["endpoint"],))
    return {"ok": True}
