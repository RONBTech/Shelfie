# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Admin commands that work without the server running.

    python -m devserver.cli set-password [--id admin] [--password ...]
    python -m devserver.cli add-user --id ramesh --role admin|manager [--password ...]
    python -m devserver.cli list-users
"""
from __future__ import annotations

import argparse
import getpass
import sys

from . import db, settings


def ask_password(given: str | None) -> str:
    if given:
        return given
    while True:
        a = getpass.getpass("New password (min 8 characters): ")
        if len(a) < 8:
            print("Too short.")
            continue
        if a == getpass.getpass("Repeat it: "):
            return a
        print("Those didn't match, try again.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="devserver.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("set-password", help="reset a sign-in password (also creates the main admin if missing)")
    sp.add_argument("--id", default=settings.ADMIN_ID)
    sp.add_argument("--password")
    au = sub.add_parser("add-user", help="add an admin or manager")
    au.add_argument("--id", required=True)
    au.add_argument("--role", choices=["admin", "manager"], default="manager")
    au.add_argument("--password")
    sub.add_parser("list-users")
    a = ap.parse_args(argv)

    db.conn()
    if a.cmd == "list-users":
        for r in db.conn().execute("SELECT u.email, COALESCE(r.role,'staff') role FROM users u LEFT JOIN role_assignments r ON r.email=u.email ORDER BY 2, 1"):
            print(f"{r['email']:40} {r['role']}")
        return 0
    email = settings.admin_email(a.id)
    pw = ask_password(a.password)
    if len(pw) < 8:
        print("Password must be at least 8 characters.", file=sys.stderr)
        return 1
    if a.cmd == "set-password":
        existing = db.conn().execute("SELECT 1 FROM role_assignments WHERE email=?", (email,)).fetchone()
        db.create_user(email, pw, None if existing else "main_admin")
        print(f"Password updated for {email}.")
    else:
        db.create_user(email, pw, a.role)
        print(f"{a.role.title()} {email} added.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
