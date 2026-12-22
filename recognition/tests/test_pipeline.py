# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from recognizer.catalog import Catalog, CatalogItem, build_labels
from recognizer.config import Settings
from recognizer.pipeline import MATCHED, UNCERTAIN, UNRECOGNISED, scan, scan_multi, select_detections
from recognizer.providers.base import Classification, Detection
from recognizer.providers.fake import FakeProvider
from recognizer.server import create_app

ITEMS = [
    CatalogItem("fx3", "Sony FX3", "Camera"),
    CatalogItem("fx30", "Sony FX30", "Camera"),
    CatalogItem("gm2", "Sony 24-70mm GM II", "Lens"),
    CatalogItem("mic", "Rode Wireless GO II", "Audio"),
]
S = Settings(supabase_url="", supabase_key="")


def catalog():
    return Catalog(S, ITEMS)


def img(w=400, h=300):
    return Image.new("RGB", (w, h), "gray")


def png_bytes():
    b = io.BytesIO()
    img().save(b, "PNG")
    return b.getvalue()


def answer(**probs):
    """classify_fn that puts the given probability on each label (by catalogue name)."""
    def fn(image, labels):
        p = {l: probs.get(l, 0.0) for l in labels}
        return Classification(p, max(0.0, 1.0 - sum(p.values())))
    return fn


def test_confident_single_is_matched():
    prov = FakeProvider(classify_fn=answer(**{"Sony FX3": 0.9, "Sony FX30": 0.05}))
    r = scan("single", png_bytes(), prov, catalog(), S)
    p = r.predictions[0]
    assert (p.status, p.item.id) == (MATCHED, "fx3")
    assert [a.item.id for a in p.alternatives][:2] == ["fx3", "fx30"]


def test_look_alike_models_are_uncertain_not_forced():
    prov = FakeProvider(classify_fn=answer(**{"Sony FX3": 0.46, "Sony FX30": 0.42}))
    p = scan("single", png_bytes(), prov, catalog(), S).predictions[0]
    assert p.status == UNCERTAIN
    assert {a.item.id for a in p.alternatives} >= {"fx3", "fx30"}


def test_none_of_these_is_unrecognised():
    prov = FakeProvider(classify_fn=answer(**{"Sony FX3": 0.05}))  # abstain mass 0.95
    p = scan("single", png_bytes(), prov, catalog(), S).predictions[0]
    assert p.status == UNRECOGNISED


def test_result_items_always_come_from_the_catalogue():
    # provider returns a label that is not in the catalogue: it must be ignored, never surfaced
    def fn(image, labels):
        return Classification({**{l: 0.0 for l in labels}, "Canon R5 (invented)": 0.99}, 0.0)
    p = scan("single", png_bytes(), FakeProvider(classify_fn=fn), catalog(), S).predictions[0]
    assert p.status != MATCHED
    assert p.item is None or p.item.id in {i.id for i in ITEMS}


def test_multi_groups_identical_models_and_counts():
    dets = [
        Detection((0.0, 0.0, 0.3, 0.4), 0.9),
        Detection((0.35, 0.0, 0.65, 0.4), 0.88),
        Detection((0.7, 0.0, 1.0, 0.4), 0.8),
    ]
    seq = iter(["Sony FX3", "Sony FX3", "Sony 24-70mm GM II"])
    prov = FakeProvider(dets, lambda image, labels: answer(**{next(seq): 0.9})(image, labels))
    r = scan_multi(img(), prov, catalog(), S)
    by_id = {p.item.id: p for p in r.predictions}
    assert by_id["fx3"].quantity == 2 and len(by_id["fx3"].boxes) == 2
    assert by_id["gm2"].quantity == 1
    assert r.detected_objects == 3


def test_multi_never_merges_uncertain_crops():
    dets = [Detection((0, 0, 0.3, 0.4), 0.9), Detection((0.4, 0, 0.7, 0.4), 0.9)]
    prov = FakeProvider(dets, answer(**{"Sony FX3": 0.45, "Sony FX30": 0.4}))
    r = scan_multi(img(), prov, catalog(), S)
    assert [p.status for p in r.predictions] == [UNCERTAIN, UNCERTAIN]


def test_detection_filtering():
    dets = [
        Detection((0, 0, 1, 1), 0.95),  # whole frame
        Detection((0.1, 0.1, 0.3, 0.3), 0.2),  # weak
        Detection((0.5, 0.5, 0.505, 0.505), 0.9),  # tiny
        Detection((0.1, 0.1, 0.4, 0.4), 0.9),  # good
        Detection((0.11, 0.1, 0.4, 0.41), 0.7),  # duplicate of the good one
    ]
    kept, skipped = select_detections(dets, S)
    assert len(kept) == 1 and kept[0].score == 0.9 and skipped == 4


def test_duplicate_names_get_unique_labels_mapping_back():
    items = [CatalogItem("a", "Tripod", "Support"), CatalogItem("b", "Tripod", "Support")]
    labels = build_labels(items, "{name}")
    assert len(labels) == 2 and {i.id for i in labels.values()} == {"a", "b"}


@pytest.fixture
def client(tmp_path):
    s = Settings(supabase_url="", supabase_key="", feedback_dir=str(tmp_path), rate_limit_per_min=3)
    prov = FakeProvider(classify_fn=answer(**{"Sony FX3": 0.9}))
    return TestClient(create_app(s, prov, Catalog(s, ITEMS)))


def test_api_scan_and_health(client):
    assert client.get("/health").json()["catalog_items"] == 4
    r = client.post("/scan", files={"image": ("a.png", png_bytes(), "image/png")}, data={"mode": "single"})
    body = r.json()
    assert r.status_code == 200 and body["predictions"][0]["item"]["id"] == "fx3"


def test_api_rejects_bad_mode_and_rate_limits(client):
    f = {"image": ("a.png", png_bytes(), "image/png")}
    assert client.post("/scan", files=f, data={"mode": "nope"}).status_code == 400
    for _ in range(3):
        client.post("/scan", files={"image": ("a.png", png_bytes(), "image/png")}, data={"mode": "single"})
    assert client.post("/scan", files={"image": ("a.png", png_bytes(), "image/png")}, data={"mode": "single"}).status_code == 429


def test_api_feedback_is_saved(client, tmp_path):
    r = client.post(
        "/feedback",
        files={"image": ("a.png", png_bytes(), "image/png")},
        data={"data": '{"mode":"single","predicted":[{"id":"fx3"}],"confirmed":[{"id":"fx30","quantity":1}]}'},
    )
    assert r.status_code == 200
    saved = list(tmp_path.rglob("*.json"))
    assert len(saved) == 1 and "fx30" in saved[0].read_text()


def test_interchangeable_items_count_as_one():
    from recognizer.pipeline import classify_image
    items = [CatalogItem(id="a", name="Lens A", category="Lens"), CatalogItem(id="b", name="Lens B", category="Lens"), CatalogItem(id="c", name="Mic", category="Audio")]
    cat = Catalog(Settings(), items=items)
    s = Settings()
    prov = FakeProvider(classify_fn=lambda img, labels: Classification({"Lens A": 0.48, "Lens B": 0.47, "Mic": 0.05}, 0.0))
    img = Image.new("RGB", (64, 64))
    assert classify_image(img, prov, cat, s).status == "uncertain"  # look-alikes alone: don't guess
    p = classify_image(img, prov, cat, s, {"a": "g", "b": "g"})
    assert p.status == "matched" and set(p.group_ids) == {"a", "b"}


def test_enroll_frames_endpoint(tmp_path):
    import numpy as np

    class StubEmbedder:
        def embed(self, images):  # a distinct unit vector per colour, no model needed
            out = []
            for im in images:
                v = np.array(im.resize((1, 1)).getpixel((0, 0)), dtype=np.float32) + 1
                out.append(np.concatenate([v, np.zeros(5, dtype=np.float32)]) / np.linalg.norm(v))
            return np.stack(out)

    class StubProvider(FakeProvider):
        embedder = StubEmbedder()

    s = Settings(supabase_url="", supabase_key="", feedback_dir=str(tmp_path), data_dir=str(tmp_path), enroll_requires_manager=False, rate_limit_per_min=100)
    c = TestClient(create_app(s, StubProvider(), Catalog(s, ITEMS)))

    def jpg(color):
        buf = io.BytesIO(); Image.new("RGB", (64, 64), color).save(buf, "JPEG"); return buf.getvalue()

    few = [("frames", (f"{i}.jpg", jpg((i * 40, 10, 10)), "image/jpeg")) for i in range(2)]
    assert c.post("/enroll/fx3/frames", files=few).status_code == 422  # too few usable frames

    many = [("frames", (f"{i}.jpg", jpg((i * 25 % 255, (i * 60) % 255, 200 - i * 10)), "image/jpeg")) for i in range(8)]
    r = c.post("/enroll/fx3/frames", files=many, data={"mode": "replace"})
    assert r.status_code == 200 and r.json()["views_saved"] >= 4
    n = r.json()["views_saved"]
    assert c.get("/enroll").json()["fx3"] == {"video": n, "video_rot": 3 * n}  # every view is also kept turned three ways
    assert len(list((tmp_path / "frames" / "fx3").glob("*.jpg"))) == n
    c.post("/enroll/fx3/frames", files=many, data={"mode": "replace"})  # filming again replaces, never piles up
    assert c.get("/enroll").json()["fx3"] == {"video": n, "video_rot": 3 * n}
    assert len(list((tmp_path / "frames" / "fx3").glob("*.jpg"))) == n
    # fingerprints lost (a model change): the next scan rebuilds them from the saved frames, nobody films again
    store = c.app.state.store
    store.clear("fx3")
    assert "fx3" not in c.get("/enroll").json()
    c.post("/scan", files={"image": ("a.png", png_bytes(), "image/png")}, data={"mode": "single"})
    assert c.get("/enroll").json()["fx3"] == {"video": n, "video_rot": 3 * n}
    # forgetting an item forgets its pictures too, and it stays forgotten
    assert c.delete("/enroll/fx3").json() == {"removed": n}
    c.post("/scan", files={"image": ("a.png", png_bytes(), "image/png")}, data={"mode": "single"})
    assert "fx3" not in c.get("/enroll").json() and not list((tmp_path / "frames" / "fx3").glob("*.jpg"))
    assert c.post("/enroll/nope/frames", files=many).status_code == 404
    assert c.post("/enroll/fx3/frames", files=[("frames", ("x.jpg", b"not an image", "image/jpeg"))] * 5).status_code == 422


def test_multi_hides_weaker_guess_of_already_matched_gear():
    dets = [Detection((0, 0, 0.3, 0.4), 0.9), Detection((0.35, 0, 0.65, 0.4), 0.8), Detection((0.7, 0, 1.0, 0.4), 0.7)]
    seq = iter([{"Sony FX3": 0.9}, {"Sony FX3": 0.45, "Sony FX30": 0.4}, {"Rode Wireless GO II": 0.4, "Sony FX30": 0.35}])
    prov = FakeProvider(dets, lambda image, labels: answer(**next(seq))(image, labels))
    r = scan_multi(img(), prov, catalog(), S)
    assert [(p.item.id, p.status, p.quantity) for p in r.predictions] == [("fx3", MATCHED, 1), ("mic", UNCERTAIN, 1)]


# ---- "does this condition photo show the gear?" ----
from recognizer.pipeline import verify_gear  # noqa: E402


def sims(*objects, **by_id):
    """similarity() for a photo with these objects in it (one dict each); keyword arguments: a photo with one object."""
    found = [dict(o) for o in objects] or [dict(by_id)]
    return lambda image: found


def test_verify_accepts_clear_gear_and_rejects_other_gear_or_nothing():
    assert verify_gear([img()], ["fx3"], S, sims(fx3=0.9, fx30=0.6)) == {"fx3": True}
    assert verify_gear([img()], ["fx3"], S, sims(fx3=0.6, fx30=0.9)) == {"fx3": False}  # clearly the sibling model
    assert verify_gear([img()], ["fx3"], S, sims(fx3=0.2, fx30=0.3)) == {"fx3": False}  # gear nobody enrolled
    assert verify_gear([img()], ["fx3"], S, lambda image: []) == {"fx3": False}  # nothing that looks like gear at all


def test_verify_judges_each_object_on_its_own():
    # an FX3 and its look-alike side by side: each is seen, though the other one scores higher against it
    both = sims({"fx3": 0.9, "fx30": 0.7}, {"fx3": 0.72, "fx30": 0.88})
    assert verify_gear([img()], ["fx3", "fx30"], S, both) == {"fx3": True, "fx30": True}
    # a second photo is only looked at for what the first did not show
    calls = []
    def one_each(image):
        calls.append(image.size)
        return [{"fx3": 0.9, "mic": 0.2}] if len(calls) == 1 else [{"fx3": 0.2, "mic": 0.9}]
    assert verify_gear([img(), img(200, 100)], ["fx3", "mic"], S, one_each) == {"fx3": True, "mic": True}
    assert verify_gear([img(), img(200, 100)], ["fx3"], S, sims(fx3=0.9)) == {"fx3": True}
    # an FX3 whose lens mount happens to look a little more like the FX30: claiming the FX30 still fails
    fx3_with_part = sims({"fx3": 0.9, "fx30": 0.8}, {"fx3": 0.77, "fx30": 0.78})
    assert verify_gear([img()], ["fx30"], S, fx3_with_part) == {"fx30": False}
    assert verify_gear([img()], ["fx3"], S, fx3_with_part) == {"fx3": True}


def test_verify_unknown_gear_and_same_as_groups():
    assert verify_gear([img()], ["fx3"], S, sims(fx3=0.9), has_references=lambda e: False) == {"fx3": None}
    # two identical lenses: a photo of either one shows "the" lens
    assert verify_gear([img()], ["gm2"], S, sims(gm2_b=0.9, mic=0.3), groups={"gm2": "g", "gm2_b": "g"}) == {"gm2": True}


def test_api_verify_endpoint(tmp_path):
    import numpy as np

    from recognizer.store import ReferenceStore

    store = ReferenceStore(tmp_path / "refs.sqlite")
    store.add("fx3", "video", np.ones(4, dtype=np.float32))
    s = Settings(supabase_url="", supabase_key="", feedback_dir=str(tmp_path), data_dir=str(tmp_path), rate_limit_per_min=100)
    c = TestClient(create_app(s, FakeProvider(classify_fn=answer(**{"Sony FX3": 0.9})), Catalog(s, ITEMS), store))
    f = [("images", ("a.png", png_bytes(), "image/png"))]
    ok = c.post("/verify", files=f, data={"equipment_ids": "fx3"}).json()
    assert ok["ok"] is True and ok["results"] == {"fx3": True}
    store.add("fx30", "video", np.ones(4, dtype=np.float32))
    bad = c.post("/verify", files=f, data={"equipment_ids": "fx30"}).json()
    assert bad["ok"] is False and bad["missing"] == ["Sony FX30"]
    assert c.post("/verify", files=f, data={"equipment_ids": "mic"}).json()["results"] == {"mic": None}  # never seen: can't check


def test_changing_the_model_sets_old_fingerprints_aside_and_keeps_a_copy(tmp_path):
    import numpy as np

    from recognizer.store import ReferenceStore

    path = tmp_path / "refs.sqlite"
    st = ReferenceStore(path)
    assert st.use_model("facebook/dinov2-small") is False  # nothing stored yet
    st.add("fx3", "video", np.ones(4, dtype=np.float32))
    assert st.use_model("facebook/dinov2-small") is False  # same model: untouched
    assert st.counts() == {"fx3": {"video": 1}}
    assert st.use_model("facebook/dinov2-base") is True  # different model: can't compare, start clean
    assert st.counts() == {}
    assert (tmp_path / "refs.dinov2-small.bak").exists()


def test_switching_to_global_token_only_converts_old_fingerprints_without_refilming(tmp_path):
    import numpy as np

    from recognizer.store import ReferenceStore

    st = ReferenceStore(tmp_path / "refs.sqlite")
    st.use_model("facebook/dinov2-base")
    cls, mean = np.array([3, 4, 0, 0], dtype=np.float32), np.array([0, 0, 5, 12], dtype=np.float32)
    old = np.concatenate([cls / 5, mean / 13])
    st.add("fx3", "video", old / np.linalg.norm(old))
    assert st.use_model("facebook/dinov2-base#cls") is False
    assert st.counts() == {"fx3": {"video": 1}}
    assert np.allclose(st.vectors(["fx3"])["fx3"][0], [0.6, 0.8, 0, 0])


def test_store_serves_fresh_vectors_after_changes_and_refuses_odd_folder_names(tmp_path):
    import numpy as np

    from recognizer.store import ReferenceStore

    st = ReferenceStore(tmp_path / "refs.sqlite")
    st.add("fx3", "video", np.ones(4, dtype=np.float32))
    assert st.vectors(["fx3", "mic"])["fx3"].shape == (1, 4)
    st.add("fx3", "video", np.zeros(4, dtype=np.float32))
    assert st.vectors(["fx3"])["fx3"].shape == (2, 4)
    st.clear("fx3")
    assert st.vectors(["fx3"]) == {}
    st.save_frames("../evil", [img()])
    assert st.frame_paths("../evil") == [] and not (tmp_path / "evil").exists()


@pytest.mark.parametrize("similarity, status", [(0.55, UNRECOGNISED), (0.66, UNCERTAIN), (0.80, MATCHED)])
def test_gear_that_was_never_enrolled_is_not_matched(similarity, status):
    """A top handle nobody had enrolled used to be suggested as the FX3. With the gear cut out, the right item scores 0.73
    and up on real photos and the closest other gear about 0.71 on average."""
    import numpy as np

    from recognizer.pipeline import classify_image
    from recognizer.providers.embedding import EmbeddingProvider

    class Store:
        def vectors(self, ids):
            return {"fx3": np.array([[1.0, 0.0]], dtype=np.float32)}

    class Embedder:
        def embed(self, images):
            return np.array([[similarity, (1 - similarity**2) ** 0.5]], dtype=np.float32)

    p = classify_image(img(), EmbeddingProvider(Store(), Embedder()), catalog(), S)
    assert p.status == status
    assert status != UNRECOGNISED or p.item is None


def test_multi_hides_unrecognised_pieces_of_matched_gear_only():
    dets = [
        Detection((0.1, 0.1, 0.5, 0.6), 0.9),  # the camera
        Detection((0.2, 0.2, 0.3, 0.3), 0.8),  # a dial on it
        Detection((0.6, 0.1, 0.9, 0.6), 0.7),  # something else, never enrolled
    ]
    seq = iter([{"Sony FX3": 0.9}, {}, {}])
    prov = FakeProvider(dets, lambda image, labels: answer(**next(seq))(image, labels))
    r = scan_multi(img(), prov, catalog(), S)
    assert [(p.status, p.boxes[0]) for p in r.predictions] == [(MATCHED, dets[0].box), (UNRECOGNISED, dets[2].box)]


def test_catalogue_photos_saved_without_an_address_are_fetched_from_the_catalogue_server(monkeypatch):
    rows = [{"id": "fx3", "name": "Sony FX3", "photo_url": "/storage/v1/object/public/inventory-photos/equipment/a.jpg"},
            {"id": "mic", "name": "Rode mic", "photo_url": "https://cdn.example.com/mic.jpg"},
            {"id": "gm2", "name": "Lens", "photo_url": None}]
    resp = type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: rows})()
    monkeypatch.setattr("recognizer.catalog.httpx.get", lambda *a, **k: resp)
    items = {i.id: i.photo_url for i in Catalog(Settings(supabase_url="http://127.0.0.1:8000", supabase_key="local")).items()}
    assert items == {"fx3": "http://127.0.0.1:8000/storage/v1/object/public/inventory-photos/equipment/a.jpg",
                     "mic": "https://cdn.example.com/mic.jpg", "gm2": None}


def test_enrolment_keeps_the_held_item_not_the_room():
    """Frames of a person turning a red item while a blue chair stands behind. The detector likes the chair more in some
    frames; the item is still what gets fingerprinted, because it is the box in a hand and the thing every frame agrees on."""
    import numpy as np

    from recognizer.providers.embedding import held_device

    def frame(x):
        im = Image.new("RGB", (400, 400), (90, 90, 90))
        im.paste((200, 30, 30), (x, 150, x + 100, 250))  # the item
        im.paste((30, 30, 200), (300, 20, 390, 120))  # the chair
        return im

    class Finder:
        def find(self, image):
            x = next(i for i in range(400) if image.getpixel((i, 200)) == (200, 30, 30)) / 400
            item = Detection((x, 0.375, x + 0.25, 0.625), 0.10)
            chair = Detection((0.75, 0.05, 0.975, 0.3), 0.30)  # scored higher than the item
            hand = Detection((x + 0.15, 0.5, x + 0.35, 0.8), 0.4)
            return [chair, item], [hand]

    def embed(images):  # mean colour as a fingerprint
        v = np.stack([np.asarray(im.convert("RGB"), dtype=np.float32).reshape(-1, 3).mean(0) + 1 for im in images])
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    frames = [frame(x) for x in (20, 60, 100, 140, 180)]
    kept, crops, others = held_device(frames, Finder(), embed)
    assert len(kept) == len(crops) == 5
    red = lambda im: np.asarray(im, dtype=np.float32).reshape(-1, 3).mean(0).argmax() == 0  # noqa: E731
    assert all(red(c) for c in crops)
    assert others and not any(red(o) for o in others)  # the chair is kept as an example of what is not gear
    assert all(c.info.get("shelfie_object") for c in crops)


def test_multi_counts_a_camera_boxed_twice_once_but_two_cameras_twice():
    dets = [
        Detection((0.1, 0.1, 0.5, 0.6), 0.9),  # a camera
        Detection((0.2, 0.2, 0.4, 0.45), 0.8),  # its lens mount, also recognised as the camera
        Detection((0.55, 0.1, 0.95, 0.6), 0.7),  # a second camera of the same model
    ]
    prov = FakeProvider(dets, answer(**{"Sony FX3": 0.9}))
    p = scan_multi(img(), prov, catalog(), S).predictions
    assert [(x.item.id, x.quantity) for x in p] == [("fx3", 2)]
    assert sorted(p[0].boxes) == sorted([dets[0].box, dets[2].box])


def test_multi_a_box_around_two_cameras_hides_neither():
    dets = [
        Detection((0.05, 0.1, 0.45, 0.6), 0.9),  # FX3
        Detection((0.55, 0.1, 0.95, 0.6), 0.8),  # FX30
        Detection((0.0, 0.05, 1.0, 0.65), 0.5),  # a box around both, which looks most like the FX3
        Detection((0.1, 0.2, 0.2, 0.3), 0.4),  # a dial on the FX3 that resembles the FX30
        Detection((0.3, 0.2, 0.4, 0.5), 0.3),  # the FX3's lens mount
        Detection((0.05, 0.4, 0.2, 0.6), 0.3),  # its grip
    ]
    seq = iter([{"Sony FX3": 0.9}, {"Sony FX30": 0.9}, {"Sony FX3": 0.9}, {"Sony FX30": 0.9}, {"Sony FX3": 0.9}, {"Sony FX3": 0.9}])
    prov = FakeProvider(dets, lambda image, labels: answer(**next(seq))(image, labels))
    p = scan_multi(img(), prov, catalog(), S).predictions
    assert sorted((x.item.id, x.quantity) for x in p) == [("fx3", 1), ("fx30", 1)]


def test_a_photo_is_looked_at_once_but_compared_afresh():
    """Taking five items checks one photo five times: the models run once, and newly enrolled gear still counts."""
    import numpy as np

    from recognizer.providers import embedding as E

    class Counting:
        tag, calls = "t", 0

        def embed(self, images):
            self.calls += 1
            return np.stack([np.array([1.0, 0.0], dtype=np.float32) for _ in images])

    class Refs:
        data = {"a": np.array([[0.6, 0.8]], dtype=np.float32)}

        def vectors(self, ids):
            return {i: self.data[i] for i in ids if i in self.data}

    emb, refs = Counting(), Refs()
    p = E.EmbeddingProvider(refs, emb)
    photo = Image.new("RGB", (40, 30), (10, 20, 30))
    assert p.object_similarities(photo, ["a"])[0]["a"] == pytest.approx(0.6)
    refs.data = {"a": np.array([[1.0, 0.0]], dtype=np.float32)}  # enrolled again
    assert p.object_similarities(photo.copy(), ["a"])[0]["a"] == pytest.approx(1.0)
    assert emb.calls == 1
    other = photo.copy()
    other.putpixel((0, 0), (11, 20, 30))
    p.object_similarities(other, ["a"])
    cut = photo.copy()
    cut.info["shelfie_object"] = True  # already cut out: not the same question as the whole photo
    p.object_similarities(cut, ["a"])
    assert emb.calls == 3
    for i in range(E.REMEMBER + 5):
        p.object_similarities(Image.new("RGB", (8, 8), (i, 0, 0)), ["a"])
    assert len(p._seen) == E.REMEMBER
