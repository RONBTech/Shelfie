# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""HTTP API used by the website.

  GET    /health
  POST   /scan             multipart: image, mode=single|multi   -> suggestions drawn from the catalogue
  POST   /feedback         multipart: image, data=<json>         -> saved for later evaluation
  GET    /enroll           -> {equipment_id: {source: n_views}}
  POST   /enroll/{id}      multipart: video, mode=replace|add     -> reference views from an enrolment video (managers only)
  DELETE /enroll/{id}      -> forget an item's views              (managers only)
Run:  uvicorn recognizer.server:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import hashlib
import io
import logging
import json
import tempfile
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, ImageOps

from .catalog import Catalog, to_public
from .config import Settings
from .feedback import save_feedback
from .frames import VideoError, process_uploaded_frames, process_video
from .pipeline import scan, verify_gear
from .providers.base import VisionProvider
from .providers.embedding import held_device, turned
from .store import SCENE, ReferenceStore


def prediction_json(p) -> dict:
    return {
        "status": p.status,
        "quantity": p.quantity,
        "confidence": round(p.confidence, 4),
        "item": to_public(p.item) if p.item else None,
        "alternatives": [{"item": to_public(a.item), "probability": round(a.probability, 4)} for a in p.alternatives],
        "boxes": [list(b) for b in p.boxes],
        "group_ids": p.group_ids,
    }


def default_provider(s: Settings, store: ReferenceStore):
    if s.provider == "mirage":
        from .providers.mirage import MirageProvider

        return MirageProvider()
    from .providers.composite import CompositeProvider
    from .providers.embedding import EmbeddingProvider
    from .providers.owl import OwlDetector

    finder = OwlDetector()  # one detector finds the gear everywhere: enrolment frames, scans and condition photos
    return CompositeProvider(detector=finder, classifier=EmbeddingProvider(store, finder=finder))


def create_app(settings: Settings | None = None, provider: VisionProvider | None = None, catalog: Catalog | None = None, store: ReferenceStore | None = None) -> FastAPI:
    s = settings or Settings()
    real_models = provider is None  # the real service, not a test with a stand-in model
    store = store or ReferenceStore(Path(s.data_dir) / "references.sqlite")
    provider = provider or default_provider(s, store)
    catalog = catalog or Catalog(s)
    app = FastAPI(title="RONB equipment recognition")
    app.add_middleware(CORSMiddleware, allow_origins=s.allowed_origins, allow_methods=["GET", "POST", "DELETE"], allow_headers=["*"], max_age=600)
    app.state.store, app.state.provider = store, provider
    hits: dict[str, deque] = defaultdict(deque)
    classifier = getattr(provider, "classifier", provider)
    embedder = getattr(classifier, "embedder", None)
    finder = getattr(classifier, "finder", None)
    focus = (lambda frames: held_device(frames, finder, embedder.embed)) if finder is not None else None  # noqa: E731

    def limit(request: Request) -> None:
        ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0].strip()
        now = time.monotonic()
        q = hits[ip]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= s.rate_limit_per_min:
            raise HTTPException(429, "Too many requests, try again in a minute.")
        q.append(now)

    async def read_upload(upload: UploadFile, cap: int, what: str) -> bytes:
        data = await upload.read(cap + 1)
        if not data:
            raise HTTPException(400, f"No {what} received.")
        if len(data) > cap:
            raise HTTPException(413, f"The {what} is too large.")
        return data

    def require_manager(request: Request) -> None:
        """Only people the inventory database says are Manager/Admin may change reference views."""
        if not s.enroll_requires_manager:
            return
        auth = request.headers.get("authorization", "")
        if not auth or not s.supabase_url:
            raise HTTPException(401, "Sign in as an admin or manager first.")
        try:
            r = httpx.post(f"{s.supabase_url}/rest/v1/rpc/get_my_role", json={}, headers={"apikey": s.supabase_key, "Authorization": auth}, timeout=10)
            role = r.json() if r.status_code == 200 else "anon"
        except Exception:
            raise HTTPException(503, "Could not verify your role right now.")
        if role not in ("main_admin", "admin", "manager"):
            raise HTTPException(403, "Only admins and managers can add reference videos.")

    refs_lock = threading.Lock()  # one writer at a time: enrolling, and rebuilding from saved frames

    def save_views(equipment_id: str, views, replace: bool) -> None:
        """Store the item's views, the same views turned (as video_rot, so view counts stay honest), what was around it
        (as not-gear examples) and the whole frames themselves (so the views can be made again later)."""
        extra = embedder.embed(turned(views.crops))
        around = embedder.embed(views.others) if views.others else []
        with refs_lock:
            if replace:
                store.clear(equipment_id, "video")
                store.clear(equipment_id, "video_rot")
                store.clear(SCENE, equipment_id)
            for v in views.vecs:
                store.add(equipment_id, "video", v)
            for v in extra:
                store.add(equipment_id, "video_rot", v)
            for v in around:
                store.add(SCENE, equipment_id, v)
            store.save_frames(equipment_id, views.frames, replace)

    def rebuild_from_frames(equipment_id: str) -> None:
        """After a model or method change the fingerprints are gone but the enrolment frames are still here: read them again."""
        with refs_lock:
            if store.counts().get(equipment_id, {}).get("video"):
                return  # another request just did it
            frames = [Image.open(p).convert("RGB") for p in store.frame_paths(equipment_id)]
            if not frames:
                return
            crops, others = frames, []
            if focus is not None:
                _, found, others = focus(frames)
                crops = found or frames  # the item can't be found any more: whole frames are better than nothing
            store.clear(equipment_id, "video_rot")
            store.clear(SCENE, equipment_id)
            for v in embedder.embed(turned(crops)):
                store.add(equipment_id, "video_rot", v)
            for v in (embedder.embed(others) if others else []):
                store.add(SCENE, equipment_id, v)
            store.clear(equipment_id, "video")
            for v in embedder.embed(crops):  # last: views under "video" mean the item is done
                store.add(equipment_id, "video", v)

    def ensure_refs() -> None:
        """Every item's catalogue photo counts as a reference (at four rotations), so items work before anyone films them.
        Items whose fingerprints were dropped by a model change are rebuilt from their saved frames."""
        if embedder is None:
            return
        counts = store.counts()
        for item in catalog.items():
            if not counts.get(item.id, {}).get("video") and store.frame_paths(item.id):
                try:
                    rebuild_from_frames(item.id)
                except Exception:  # a damaged frame must not stop everyone else from scanning
                    pass
            if not item.photo_url:
                continue
            key = hashlib.sha1(f"device4 {item.photo_url}".encode()).hexdigest()
            if store.has_key(item.id, "catalogue", key):
                continue
            try:
                r = httpx.get(item.photo_url, timeout=15)
                r.raise_for_status()
                img = ImageOps.exif_transpose(Image.open(io.BytesIO(r.content))).convert("RGB")
                img.thumbnail((800, 800))
                img = classifier.objects(img)[0] if hasattr(classifier, "objects") else img  # the gear itself, not the table it is on
                vecs = embedder.embed([img, *turned([img])])
            except Exception:
                continue
            store.clear(item.id, "catalogue")
            for v in vecs:
                store.add(item.id, "catalogue", v, key)

    def do_scan(mode: str, data: bytes):
        ensure_refs()
        return scan(mode, data, provider, catalog, s, store.groups())

    def verify(images: list[Image.Image], equipment_ids: list[str]) -> dict[str, bool | None]:
        """Does a condition photo show this gear? (called by the website, and by the server when gear is taken or returned)"""
        ensure_refs()
        counts, groups = store.counts(), store.groups()

        def has_refs(eid: str) -> bool:
            key = groups.get(eid, eid)
            return any(counts.get(m) for m in {eid} | {m for m, g in groups.items() if g == key})

        if hasattr(classifier, "object_similarities"):
            ids = [i.id for i in catalog.items()]
            similarity = lambda img: classifier.object_similarities(img, ids)  # noqa: E731
        else:  # other providers only give probabilities for the whole photo: use those as the score
            from .catalog import build_labels

            labels = build_labels(catalog.items(), s.label_template)

            def similarity(img):
                c = provider.classify(img, list(labels.keys()), [i.id for i in labels.values()])
                return [{labels[l].id: p for l, p in c.probabilities.items() if l in labels}]

        return verify_gear(images, equipment_ids, s, similarity, groups, has_refs)

    app.state.verify = verify

    if real_models:  # get fingerprints and models ready before anyone scans
        def warm_up():
            for wait in (3, 10, 30, 60):  # the catalogue may be served by the same process, which is still starting
                time.sleep(wait)
                try:
                    ensure_refs()
                    blank = Image.new("RGB", (64, 64))
                    embedder.embed([blank])  # load the models now (onto the GPU, if any), not during someone's first scan
                    if finder is not None:
                        finder.find(blank)
                    return
                except Exception as exc:  # noqa: BLE001
                    logging.getLogger("shelfie.ai").warning("AI warm-up will retry: %s", exc)

        threading.Thread(target=warm_up, daemon=True, name="shelfie-ai-warm-up").start()

    @app.post("/verify")
    async def verify_endpoint(request: Request, images: list[UploadFile] = File(...), equipment_ids: str = Form(...)):
        """Photos taken for a Take / Return: {"ok": false} when one of the named items is not in them."""
        limit(request)
        ids = [i for i in equipment_ids.split(",") if i][:30]
        if not ids or len(images) > 8:
            raise HTTPException(400, "Send 1 to 8 photos and at least one item.")
        raw = [await read_upload(f, s.max_image_bytes, "photo") for f in images]

        def work():
            imgs = []
            for data in raw:
                try:
                    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
                except Exception:
                    raise HTTPException(422, "One of the photos is not a valid image.")
                im.thumbnail((s.max_image_side, s.max_image_side))
                imgs.append(im)
            return verify(imgs, ids)

        results = await run_in_threadpool(work)
        names = {i.id: i.name for i in catalog.items()}
        return {"ok": all(v is not False for v in results.values()), "results": results,
                "missing": [names.get(e, e) for e, v in results.items() if v is False]}

    @app.get("/health")
    def health():
        try:
            n = len(catalog.items())
        except Exception as exc:
            return {"ok": False, "provider": provider.name, "error": str(exc)}
        enrolled = sum(1 for v in store.counts().values() if v.get("video"))
        out = {"ok": True, "provider": provider.name, "catalog_items": n, "items_with_video": enrolled}
        if embedder is not None and getattr(embedder, "_model", None) is not None:  # only once a model is loaded: never load one for a health check
            from .compute import describe

            out["runs_on"] = describe()
        return out

    @app.post("/scan")
    async def scan_endpoint(request: Request, image: UploadFile = File(...), mode: str = Form("single")):
        limit(request)
        if mode not in ("single", "multi"):
            raise HTTPException(400, "mode must be 'single' or 'multi'")
        data = await read_upload(image, s.max_image_bytes, "image")
        try:
            result = await run_in_threadpool(do_scan, mode, data)
        except Exception as exc:
            raise HTTPException(500, f"Recognition failed: {exc}") from exc
        return {
            "mode": result.mode,
            "provider": result.provider,
            "detected_objects": result.detected_objects,
            "skipped_objects": result.skipped_objects,
            "predictions": [prediction_json(p) for p in result.predictions],
        }

    @app.post("/feedback")
    async def feedback_endpoint(request: Request, image: UploadFile = File(...), data: str = Form(...)):
        limit(request)
        try:
            payload = json.loads(data)
            assert isinstance(payload, dict)
        except Exception:
            raise HTTPException(400, "data must be a JSON object")
        img = await read_upload(image, s.max_image_bytes, "image")
        allowed = {k: payload.get(k) for k in ("mode", "predicted", "confirmed", "app_version")}
        fid = save_feedback(s.feedback_dir, img, {**allowed, "provider": provider.name})
        return {"saved": fid}

    @app.get("/enroll")
    def enroll_status():
        return store.counts()

    def check_enrollable(equipment_id: str) -> None:
        if equipment_id not in {i.id for i in catalog.items()}:
            catalog.invalidate()
            if equipment_id not in {i.id for i in catalog.items()}:
                raise HTTPException(404, "That gear is not in the catalogue.")

    def report_json(equipment_id: str, report) -> dict:
        return {
            "equipment_id": equipment_id,
            "views_saved": report.selected,
            "duration": round(report.duration, 1),
            "frames_checked": report.candidates,
            "sharp_frames": report.sharp,
            "warnings": report.warnings,
            "total_views": store.counts().get(equipment_id, {}).get("video", 0),
        }

    @app.post("/enroll/{equipment_id}/frames")
    async def enroll_frames(request: Request, equipment_id: str, frames: list[UploadFile] = File(...), mode: str = Form("replace")):
        """Frames the phone already extracted from the enrolment video (the normal path)."""
        limit(request)
        if embedder is None:
            raise HTTPException(501, "This provider does not use reference images.")
        if mode not in ("replace", "add"):
            raise HTTPException(400, "mode must be 'replace' or 'add'")
        if len(frames) > 60:
            raise HTTPException(413, "Too many frames (60 at most).")
        raw = [await read_upload(f, 3 * 1024 * 1024, "frame") for f in frames]

        def work():
            require_manager(request)
            check_enrollable(equipment_id)
            imgs = []
            for data in raw:
                try:
                    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
                except Exception:
                    raise HTTPException(422, "One of the frames is not a valid image.")
                im.thumbnail((800, 800))
                imgs.append(im)
            try:
                views = process_uploaded_frames(imgs, embedder.embed, focus)
            except VideoError as e:
                raise HTTPException(422, str(e)) from e
            save_views(equipment_id, views, mode == "replace")
            return views.report

        report = await run_in_threadpool(work)
        return report_json(equipment_id, report)

    @app.post("/enroll/{equipment_id}")
    async def enroll(request: Request, equipment_id: str, video: UploadFile = File(...), mode: str = Form("replace")):
        limit(request)
        if embedder is None:
            raise HTTPException(501, "This provider does not use reference videos.")
        if mode not in ("replace", "add"):
            raise HTTPException(400, "mode must be 'replace' or 'add'")
        data = await read_upload(video, s.max_video_bytes, "video")

        def work():
            require_manager(request)
            check_enrollable(equipment_id)
            with tempfile.TemporaryDirectory() as t:
                path = Path(t) / "upload.bin"
                path.write_bytes(data)
                try:
                    views = process_video(path, embedder.embed, focus)
                except VideoError as e:
                    raise HTTPException(422, str(e)) from e
            save_views(equipment_id, views, mode == "replace")
            return views.report

        report = await run_in_threadpool(work)
        return report_json(equipment_id, report)

    @app.get("/groups")
    def groups_status():
        out: dict[str, list[str]] = {}
        for eid, gid in store.groups().items():
            out.setdefault(gid, []).append(eid)
        return {eid: sorted(set(m) - {eid}) for m in out.values() for eid in m}

    @app.post("/groups/{equipment_id}")
    async def groups_set(request: Request, equipment_id: str):
        """Body {"same_as": [ids]}: these items are interchangeable. An empty list removes the item from its group."""
        await run_in_threadpool(require_manager, request)
        body = await request.json()
        same = [str(x) for x in body.get("same_as", []) if x != equipment_id]
        def apply():
            known = {i.id for i in catalog.items()}
            if equipment_id not in known or any(x not in known for x in same):
                raise HTTPException(404, "Unknown gear id.")
            if same:
                store.set_group(equipment_id, same)
            else:
                store.leave_group(equipment_id)

        await run_in_threadpool(apply)
        return {"ok": True}

    @app.delete("/enroll/{equipment_id}")
    async def enroll_delete(request: Request, equipment_id: str):
        await run_in_threadpool(require_manager, request)
        with refs_lock:
            store.delete_frames(equipment_id)
            store.clear(equipment_id, "video_rot")
            store.clear(SCENE, equipment_id)
            return {"removed": store.clear(equipment_id, "video")}

    return app


def _make_default():
    return create_app()


def __getattr__(name):  # lazy module attribute so importing the module never loads models
    if name == "app":
        globals()["app"] = _make_default()
        return globals()["app"]
    raise AttributeError(name)
