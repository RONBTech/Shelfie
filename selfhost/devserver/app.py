# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Everything on one port: the website + database/login/photo API + (optional) AI recognition.

    /                                 the website (its code is unchanged; /config.js is generated here)
    /rest/v1  /auth/v1  /storage/v1   Supabase-compatible API backed by SQLite in selfhost/data/
    /ai                               equipment recognition + video enrolment (only if the AI packages are installed)
    /brand/logo                       your logo: put logo.png / logo.svg / logo.jpg in selfhost/data/brand/
"""
from __future__ import annotations

import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import db, settings
from . import approvals, auth, photogate, push, rest, storage, web  # noqa: E402

ROOT = settings.ROOT
sys.path.insert(0, str(ROOT / "recognition"))
BRAND_DIR = db.DATA / "brand"
BRAND_DIR.mkdir(exist_ok=True)


def build() -> FastAPI:
    db.conn()
    first_password = db.seed_admin()

    @asynccontextmanager
    async def lifespan(_app):
        if settings.PUSH:
            push.start_loop()  # reminder notifications run for as long as the server does
        yield

    app = FastAPI(title=f"{settings.NAME} server", lifespan=lifespan)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith("/assets/") and resp.status_code in (200, 304):
            resp.headers["Cache-Control"] = "public, max-age=86400"
        resp.headers.setdefault("Cache-Control", "no-store")  # data and sign-in are never stored; web.py says what may be
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return resp

    app.add_middleware(web.CompressData)
    app.include_router(auth.router)
    app.include_router(storage.router)
    app.include_router(rest.router)
    app.include_router(push.router)
    push.ensure_tables()
    approvals.ensure_tables()
    db.relative_photo_urls()

    ai_on = settings.ai_enabled()
    if ai_on:
        from recognizer.config import Settings
        from recognizer.server import create_app as create_ai

        ai_dir = db.DATA / "ai"
        ai_app = create_ai(Settings(
            supabase_url=f"http://127.0.0.1:{settings.PORT}", supabase_key="local", allowed_origins=settings.ALLOWED_ORIGINS,
            feedback_dir=str(ai_dir / "feedback"), data_dir=str(ai_dir), catalog_ttl=2, rate_limit_per_min=600,
        ))
        app.mount("/ai", ai_app)
        photogate.hook = ai_app.state.verify

    @app.get("/config.js")
    def config_js(request: Request):
        origin = f"{request.headers.get('x-forwarded-proto', request.url.scheme)}://{request.headers.get('host', f'localhost:{settings.PORT}')}"
        q = lambda v: '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'
        return PlainTextResponse(
            f"export const SUPABASE_URL = {q(origin)};\n"
            'export const SUPABASE_PUBLISHABLE_KEY = "selfhost";\n'
            f"export const MAIN_ADMIN_EMAIL = {q(settings.admin_email())};\n"
            'export const STORAGE_BUCKET = "inventory-photos";\n'
            f"export const RECOGNITION_API_URL = {q(origin + '/ai' if ai_on else '')};\n"
            f"export const BRAND_NAME = {q(settings.NAME)};\n"
            f"export const BRAND_LOGO = {q('/brand/logo' if next(BRAND_DIR.glob('logo.*'), None) else 'assets/logo.png')};\n"
            f"export const ID_DOMAIN = {q(settings.ID_DOMAIN)};\n",
            media_type="text/javascript",
        )

    @app.get("/brand/logo")
    def brand_logo():
        f = next(BRAND_DIR.glob("logo.*"), None)
        return FileResponse(f or ROOT / "assets" / "logo.png", headers={"Cache-Control": "public, max-age=3600"})


    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse({
            "name": settings.NAME, "short_name": settings.NAME, "start_url": "/", "display": "standalone",
            "background_color": "#0d0e11", "theme_color": "#0d0e11",
            "icons": [{"src": "/assets/logo.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/assets/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"}],
        }, media_type="application/manifest+json")

    def page(name: str, media_type: str):
        def send(request: Request):
            return web.page_file(request, ROOT / name, media_type)

        return send

    for name in ("app.js", "frames.js", "sw.js"):
        app.add_api_route(f"/{name}", page(name, "text/javascript"), include_in_schema=False)
    app.add_api_route("/styles.css", page("styles.css", "text/css"), include_in_schema=False)
    app.add_api_route("/", page("index.html", "text/html"), include_in_schema=False)
    app.add_api_route("/health", lambda: {"ok": True, "ai": ai_on}, include_in_schema=False)
    app.mount("/assets", StaticFiles(directory=ROOT / "assets"), name="assets")

    if first_password:
        print(f"\n  First start: admin created. Sign-in saved in {db.DATA / 'credentials.txt'}\n")
    return app


app = build()
