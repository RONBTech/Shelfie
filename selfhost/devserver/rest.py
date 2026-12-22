# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""The slice of PostgREST that the website uses: select (filters, order, limit, one embedded relation),
insert, update, delete, rpc dispatch. Returns the same JSON shapes and error envelopes."""
from __future__ import annotations

import json
import re
import sqlite3

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from . import auth, db, photogate, rpc

router = APIRouter(prefix="/rest/v1")
EMBEDS = {("bookings", "booking_units"): ("booking_units", "booking_id", "id")}
MANAGER = {"main_admin", "admin", "manager"}
ADMIN = {"main_admin", "admin"}
# who may write directly (everything else goes through rpc functions, like the real RLS setup)
WRITE_ROLES = {
    "equipment": MANAGER, "equipment_units": MANAGER, "role_assignments": {"main_admin"},
    "checkouts": ADMIN, "profiles": {"staff"} | MANAGER, "bookings": set(), "booking_units": set(),
}


def err(status: int, message: str, code: str = "PGRST000") -> JSONResponse:
    return JSONResponse({"code": code, "message": message, "details": None, "hint": None}, status_code=status)


def split_top(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    if cur:
        out.append(cur)
    return [p.strip() for p in out if p.strip()]


def coerce(table: str, col: str, raw):
    typ = db.SCHEMA[table][col]
    if raw is None:
        return None
    if typ == "ts":
        return db.norm_ts(raw)
    if typ == "bool":
        return 1 if raw in (True, "true", 1, "1") else 0
    if col.endswith("photo_url"):
        return db.local_photo(raw)
    return raw


def build_where(table: str, params) -> tuple[str, list]:
    clauses, args = [], []
    reserved = {"select", "order", "limit", "offset", "on_conflict", "columns"}
    for key, value in params.multi_items():
        if key in reserved:
            continue
        if key not in db.SCHEMA[table]:
            raise ValueError(f'column "{key}" does not exist')
        op, _, val = value.partition(".")
        col = f'"{key}"'
        if op == "eq":
            clauses.append(f"{col} = ?"); args.append(coerce(table, key, val))
        elif op == "neq":
            clauses.append(f"{col} IS NOT ?"); args.append(coerce(table, key, val))
        elif op in ("gt", "gte", "lt", "lte"):
            clauses.append(f"{col} {dict(gt='>', gte='>=', lt='<', lte='<=')[op]} ?"); args.append(coerce(table, key, val))
        elif op in ("like", "ilike"):
            clauses.append(f"{col} LIKE ?"); args.append(val.replace("*", "%"))
        elif op == "in":
            items = [x.strip().strip('"') for x in val.strip("()").split(",") if x.strip()]
            clauses.append(f"{col} IN ({','.join('?' * len(items)) or 'NULL'})"); args += [coerce(table, key, x) for x in items]
        elif op == "is":
            clauses.append(f"{col} IS NULL" if val == "null" else f"{col} = ?")
            if val != "null":
                args.append(1 if val == "true" else 0)
        else:
            raise ValueError(f"unsupported filter {op}")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", args


def select_rows(table: str, params) -> list[dict]:
    where, args = build_where(table, params)
    order = ""
    if params.get("order"):
        parts = []
        for o in params["order"].split(","):
            col, _, direction = o.partition(".")
            if col not in db.SCHEMA[table]:
                raise ValueError(f'column "{col}" does not exist')
            parts.append(f'"{col}" {"DESC" if direction.startswith("desc") else "ASC"}')
        order = " ORDER BY " + ", ".join(parts)
    limit = f" LIMIT {int(params['limit'])}" if params.get("limit") else ""
    rows = db.conn().execute(f'SELECT * FROM "{table}"{where}{order}{limit}', args).fetchall()
    result = [db.to_json_row(table, r) for r in rows]

    sel = params.get("select", "*")
    items = split_top(sel)
    cols = [i for i in items if "(" not in i]
    embeds = [i for i in items if "(" in i]
    for e in embeds:
        rel, inner = e[: e.index("(")], e[e.index("(") + 1 : -1]
        spec = EMBEDS.get((table, rel))
        if not spec:
            raise ValueError(f"no relationship {table}->{rel}")
        child, fk, pk = spec
        inner_cols = [c.strip() for c in inner.split(",")]
        for r in result:
            kids = db.conn().execute(f'SELECT * FROM "{child}" WHERE "{fk}" = ?', (r[pk],)).fetchall()
            r[rel] = [{c: k[c] for c in (db.SCHEMA[child] if inner_cols == ["*"] else inner_cols)} for k in kids]
    if cols and "*" not in cols:
        keep = set(cols) | {e[: e.index("(")] for e in embeds}
        result = [{k: v for k, v in r.items() if k in keep} for r in result]
    return result


def one_or_error(rows: list[dict], request: Request):
    if "application/vnd.pgrst.object+json" in request.headers.get("accept", ""):
        if len(rows) != 1:
            return err(406, "JSON object requested, multiple (or no) rows returned", "PGRST116")
        return JSONResponse(rows[0])
    return JSONResponse(rows)


def allowed(table: str, request: Request) -> bool:
    role = auth.role_of(request)
    if table == "profiles":
        return auth.current_user(request) is not None
    return role in WRITE_ROLES.get(table, set())


@router.api_route("/rpc/{fn}", methods=["POST"])
async def rpc_call(fn: str, request: Request):
    body = await request.json() if (await request.body()) else {}
    if isinstance(body, dict):
        body = {k: db.local_photo(v) if k.endswith("photo_url") else v for k, v in body.items()}
    try:
        await run_in_threadpool(photogate.check, fn, body)  # off the event loop: it asks the AI service, which calls back into this server
        return JSONResponse(rpc.call(fn, body, request))
    except rpc.RpcError as e:
        return err(e.status, e.message, e.code)
    except KeyError:
        return err(404, f"function {fn} not found", "PGRST202")


@router.api_route("/{table}", methods=["GET", "POST", "PATCH", "DELETE"])
async def table_route(table: str, request: Request):
    if table not in db.SCHEMA:
        return err(404, f'relation "{table}" does not exist', "42P01")
    params = request.query_params
    want_rows = "return=representation" in request.headers.get("prefer", "")
    try:
        with db._lock:
            c = db.conn()
            if request.method == "GET":
                if table in ("profiles", "role_assignments") and auth.role_of(request) == "anon":
                    return one_or_error([], request)
                if table == "role_assignments" and auth.role_of(request) not in MANAGER:
                    return one_or_error([], request)
                return one_or_error(select_rows(table, params), request)

            if not allowed(table, request):
                return err(401 if auth.current_user(request) is None else 403, "new row violates row-level security policy", "42501")

            if request.method == "POST":
                payload = await request.json()
                rows_in = payload if isinstance(payload, list) else [payload]
                created = []
                for r in rows_in:
                    row = {c: None for c in db.SCHEMA[table]}
                    row.update({k: v for k, v in r.items() if k in db.SCHEMA[table]})
                    pk = db.PRIMARY.get(table)
                    if pk == "id" and not row.get("id"):
                        row["id"] = db.new_id()
                    ts = db.now_iso()
                    for col, typ in db.SCHEMA[table].items():
                        if col in ("created_at", "updated_at") and not row.get(col):
                            row[col] = ts
                    defaults = {"equipment_units": dict(status="available", condition="good", serial_number="", notes=""), "equipment": dict(description="", category="Camera"),
                                "role_assignments": dict(notify_on_take=False, notification_email="")}.get(table, {})
                    for k, v in defaults.items():
                        if row.get(k) is None:
                            row[k] = v
                    for k in list(row):
                        row[k] = coerce(table, k, row[k])
                    cols = list(row)
                    try:
                        c.execute(f'INSERT INTO "{table}" ({",".join(chr(34)+k+chr(34) for k in cols)}) VALUES ({",".join("?" * len(cols))})', [row[k] for k in cols])
                    except sqlite3.IntegrityError as e:
                        return err(409, f"duplicate key value violates unique constraint ({e})", "23505")
                    created.append(db.to_json_row(table, c.execute(f'SELECT * FROM "{table}" WHERE rowid = last_insert_rowid()').fetchone()))
                if not want_rows:
                    return Response(status_code=201)
                if "application/vnd.pgrst.object+json" in request.headers.get("accept", ""):
                    return JSONResponse(created[0], status_code=201) if len(created) == 1 else err(406, "JSON object requested, multiple (or no) rows returned", "PGRST116")
                return JSONResponse(created, status_code=201)

            where, args = build_where(table, params)
            if not where:
                return err(400, "DELETE/PATCH requires a filter", "21000")
            if request.method == "PATCH":
                patch = {k: coerce(table, k, v) for k, v in (await request.json()).items() if k in db.SCHEMA[table]}
                if "updated_at" in db.SCHEMA[table]:
                    patch["updated_at"] = db.now_iso()
                sets = ",".join(f'"{k}" = ?' for k in patch)
                c.execute(f'UPDATE "{table}" SET {sets}{where}', [*patch.values(), *args])
                rows = c.execute(f'SELECT * FROM "{table}"{where}', args).fetchall() if want_rows else []
                return one_or_error([db.to_json_row(table, r) for r in rows], request) if want_rows else Response(status_code=204)
            if request.method == "DELETE":
                ids = [r for r in c.execute(f'SELECT * FROM "{table}"{where}', args).fetchall()]
                c.execute(f'DELETE FROM "{table}"{where}', args)
                if table == "equipment":  # ON DELETE CASCADE, like the real schema
                    for r in ids:
                        c.execute("DELETE FROM equipment_units WHERE equipment_id=?", (r["id"],))
                        c.execute("DELETE FROM embeddings WHERE equipment_id=?", (r["id"],))
                return JSONResponse([db.to_json_row(table, r) for r in ids]) if want_rows else Response(status_code=204)
    except ValueError as e:
        return err(400, str(e), "PGRST100")
    return err(405, "method not allowed")
