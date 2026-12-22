# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import ipaddress
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import db

SECRET_FILE = db.DATA / "jwt.secret"
if not SECRET_FILE.exists():
    SECRET_FILE.write_text(secrets.token_hex(32))
SECRET = SECRET_FILE.read_text().strip().encode()
router = APIRouter(prefix="/auth/v1")


def hash_password(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 120_000).hex()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign(claims: dict) -> str:
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps(claims).encode())
    sig = _b64(hmac.new(SECRET, f"{head}.{body}".encode(), hashlib.sha256).digest())
    return f"{head}.{body}.{sig}"


def verify(token: str) -> dict | None:
    try:
        head, body, sig = token.split(".")
        good = _b64(hmac.new(SECRET, f"{head}.{body}".encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        claims = json.loads(_unb64(body))
        return claims if claims.get("exp", 0) > time.time() else None
    except Exception:
        return None


def current_user(request: Request) -> dict | None:
    h = request.headers.get("authorization", "")
    claims = verify(h[7:]) if h.lower().startswith("bearer ") else None
    return claims if claims and claims.get("role") == "authenticated" else None


def role_of(request: Request) -> str:
    u = current_user(request)
    if not u:
        return "anon"
    row = db.conn().execute("SELECT role FROM role_assignments WHERE email=?", (u["email"],)).fetchone()
    return row["role"] if row else "staff"


def user_json(uid: str, email: str, created: str) -> dict:
    return {"id": uid, "aud": "authenticated", "role": "authenticated", "email": email, "email_confirmed_at": created,
            "app_metadata": {"provider": "email"}, "user_metadata": {}, "created_at": created, "updated_at": created}


def session_for(uid: str, email: str, created: str) -> dict:
    exp = int(time.time()) + 3600
    access = sign({"sub": uid, "email": email, "role": "authenticated", "aud": "authenticated", "exp": exp})
    refresh = sign({"sub": uid, "email": email, "typ": "refresh", "exp": int(time.time()) + 86400 * 30, "role": "refresh"})
    return {"access_token": access, "token_type": "bearer", "expires_in": 3600, "expires_at": exp, "refresh_token": refresh, "user": user_json(uid, email, created)}


# Wrong-password limit: after too many misses, sign-in is refused for a while, even with the right password.
# Counted per account (so spreading guesses over many addresses doesn't help) and per address.
WINDOW = 15 * 60
MAX_PER_ACCOUNT = 8
MAX_PER_ADDRESS = 20
_misses: dict[str, list[float]] = {}
_misses_lock = threading.Lock()


def client_address(request: Request) -> str:
    """The visitor's address. Behind a tunnel or proxy on this machine, the address it passes on."""
    peer = request.client.host if request.client else ""
    try:
        local = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        local = False
    if local:
        fwd = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        return fwd or peer
    return peer


def _recent(key: str, now: float) -> list[float]:
    times = [t for t in _misses.get(key, []) if now - t < WINDOW]
    if times:
        _misses[key] = times
    else:
        _misses.pop(key, None)
    return times


def locked_for(email: str, address: str) -> int:
    """Seconds until sign-in is allowed again (0 = allowed now)."""
    now = time.time()
    with _misses_lock:
        wait = 0
        for key, limit in ((f"acct:{email}", MAX_PER_ACCOUNT), (f"addr:{address}", MAX_PER_ADDRESS)):
            times = _recent(key, now)
            if len(times) >= limit:
                wait = max(wait, int(times[-limit] + WINDOW - now) + 1)
        return wait


def note_miss(email: str, address: str) -> None:
    now = time.time()
    with _misses_lock:
        if len(_misses) > 5000:  # keep memory bounded: forget anything past the window
            for key in list(_misses):
                _recent(key, now)
        for key in (f"acct:{email}", f"addr:{address}"):
            _misses.setdefault(key, []).append(now)


def note_success(email: str) -> None:
    with _misses_lock:
        _misses.pop(f"acct:{email}", None)


@router.post("/token")
async def token(request: Request, grant_type: str = ""):
    body = await request.json()
    c = db.conn()
    if grant_type == "password":
        email, address = (body.get("email") or "").strip().lower(), client_address(request)
        wait = locked_for(email, address)
        if wait:
            msg = f"Too many wrong passwords. Try again in {max(1, round(wait / 60))} min."
            return JSONResponse({"error": "too_many_requests", "error_description": msg, "msg": msg, "code": 429}, status_code=429, headers={"Retry-After": str(wait)})
        row = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not row or not hmac.compare_digest(row["pw_hash"], hash_password(body.get("password") or "", row["salt"])):
            note_miss(email, address)
            return JSONResponse({"error": "invalid_grant", "error_description": "Invalid login credentials", "msg": "Invalid login credentials", "code": 400}, status_code=400)
        note_success(email)
        return session_for(row["id"], row["email"], row["created_at"])
    if grant_type == "refresh_token":
        claims = verify(body.get("refresh_token") or "")
        if not claims or claims.get("typ") != "refresh":
            return JSONResponse({"error": "invalid_grant", "error_description": "Invalid Refresh Token", "msg": "Invalid Refresh Token"}, status_code=400)
        row = c.execute("SELECT * FROM users WHERE id=?", (claims["sub"],)).fetchone()
        if not row:
            return JSONResponse({"error": "invalid_grant", "msg": "User not found"}, status_code=400)
        return session_for(row["id"], row["email"], row["created_at"])
    raise HTTPException(400, "unsupported grant_type")


@router.get("/user")
def user(request: Request):
    u = current_user(request)
    if not u:
        return JSONResponse({"msg": "invalid JWT", "code": 401}, status_code=401)
    row = db.conn().execute("SELECT * FROM users WHERE id=?", (u["sub"],)).fetchone()
    return user_json(row["id"], row["email"], row["created_at"])


@router.post("/logout")
def logout():
    return Response(status_code=204)
