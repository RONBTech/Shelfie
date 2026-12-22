# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Compare embedding models on your own gear.  See benchmark/README.md.

    cd recognition && ../selfhost/venv/bin/python -m benchmark.run  [--models small,base] [--data benchmark/data]

Folder layout (one folder per item):
    benchmark/data/<item name>/video.mp4        the enrolment video (what an admin would film)
    benchmark/data/<item name>/catalogue.jpg    optional: the catalogue photo
    benchmark/data/<item name>/photos/*.jpg     real take/return style photos of that item (never used as references)
    benchmark/data/_other/*.jpg                 optional: photos with none of the items (desk, bag, other gear)
    benchmark/data/_both/*.jpg                  optional: photos that show every item at once (a take of several things)
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from recognizer.frames import process_video
from recognizer.config import Settings
from recognizer.providers.embedding import Embedder, turned

MODELS = {"small": "facebook/dinov2-small", "base": "facebook/dinov2-base", "large": "facebook/dinov2-large"}
IMG = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
VIDEO = {".mp4", ".mov", ".m4v", ".webm"}


def load(p: Path) -> Image.Image:
    im = ImageOps.exif_transpose(Image.open(p)).convert("RGB")
    im.thumbnail((1600, 1600))
    return im


_FINDER = None


def finder():
    """The detector that cuts the gear out (loaded once, shared by every model)."""
    global _FINDER
    if _FINDER is None:
        from recognizer.providers.owl import OwlDetector

        _FINDER = OwlDetector()
    return _FINDER


def read_data(root: Path):
    items = {}
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("_")):
        vids = [f for f in d.iterdir() if f.suffix.lower() in VIDEO]
        photos = sorted(f for f in (d / "photos").glob("*") if f.suffix.lower() in IMG) if (d / "photos").is_dir() else []
        cat = next((f for f in d.iterdir() if f.stem.lower() == "catalogue" and f.suffix.lower() in IMG), None)
        if vids and photos:
            items[d.name] = {"video": vids[0], "catalogue": cat, "photos": photos}
        else:
            print(f"skipping {d.name}: needs a video and at least one photo in photos/")
    other = root / "_other"
    others = sorted(f for f in other.glob("*") if f.suffix.lower() in IMG) if other.is_dir() else []
    both_dir = root / "_both"
    both = sorted(f for f in both_dir.glob("*") if f.suffix.lower() in IMG) if both_dir.is_dir() else []
    return items, others, both


def run(name: str, model: str, items: dict, others: list[Path], both: list[Path], min_sims: list[float]):
    """Enrol each item from its video exactly as the app does (gear cut out of each frame), then match the photos."""
    from recognizer.providers.embedding import EmbeddingProvider, held_device
    from recognizer.store import SCENE

    emb = Embedder(model)
    emb.embed([Image.new("RGB", (64, 64))])  # load the model before timing

    class Refs:  # an in-memory stand-in for the reference store
        def __init__(self):
            self.v = {}

        def vectors(self, ids):
            return {i: self.v[i] for i in ids if i in self.v}

    refs = Refs()
    t_enrol = time.time()
    focus = lambda frames: held_device(frames, finder(), emb.embed)  # noqa: E731
    around = []
    for n, it in items.items():
        views = process_video(it["video"], emb.embed, focus)
        v = [views.vecs, emb.embed(turned(views.crops))]
        if it["catalogue"]:
            cat = EmbeddingProvider(refs, emb, finder()).objects(load(it["catalogue"]))[0]
            v.append(emb.embed([cat, *turned([cat])]))
        refs.v[n] = np.vstack(v)
        around += views.others
        print(f"  {n}: {len(views.crops)} views" + (f" ({'; '.join(views.report.warnings)})" if views.report.warnings else ""))
    if around:
        refs.v[SCENE] = emb.embed(around)
    enrol_s = time.time() - t_enrol
    prov = EmbeddingProvider(refs, emb, finder())
    names = list(items)
    t_q, sims = time.time(), []  # (true item / None / "*", [per-object {item: sim}], path)
    for n, it in items.items():
        sims += [(n, prov.object_similarities(load(p), names), p) for p in it["photos"]]
    sims += [(None, prov.object_similarities(load(p), names), p) for p in others]
    sims += [("*", prov.object_similarities(load(p), names), p) for p in both]
    per_img = (time.time() - t_q) / max(len(sims), 1)
    best = lambda per: {k: max((o[k] for o in per), default=0.0) for k in names}  # noqa: E731

    # 1. which item is it? (only photos of known items)
    known = [(t, best(per), p) for t, per, p in sims if t and t != "*"]
    top1 = [max(s, key=s.get) == t for t, s, p in known]
    wrong = [(p.name, t, max(s, key=s.get)) for (t, s, p), ok in zip(known, top1) if not ok]
    # 2. the photo check, object by object: right claim should pass, wrong claim should fail, no-gear photos should fail
    out = {"model": name, "per_image_s": per_img, "enrol_s": enrol_s, "top1": sum(top1) / max(len(top1), 1), "n_known": len(known), "wrong": wrong, "verify": {}}
    from recognizer.pipeline import verify_gear

    for ms in min_sims:
        right = wrong_claims = blank = 0
        nr = nw = nb = 0
        st = Settings(verify_min_sim=ms)
        for t, per, p in sims:
            for claim in names:
                accept = verify_gear([None], [claim], st, lambda _: per)[claim]  # the app's own photo check
                if t == claim or t == "*": nr += 1; right += accept
                elif t: nw += 1; wrong_claims += accept
                else: nb += 1; blank += accept
        out["verify"][ms] = {"good_photos_accepted": right / max(nr, 1), "wrong_gear_accepted": wrong_claims / max(nw, 1) if nw else None, "no_gear_accepted": blank / max(nb, 1) if nb else None}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="benchmark/data")
    ap.add_argument("--models", default="small,base")
    a = ap.parse_args()
    root = Path(a.data)
    if not root.is_dir():
        sys.exit(f"No folder {root}. See benchmark/README.md for the layout.")
    items, others, both = read_data(root)
    if len(items) < 2:
        sys.exit("Need at least two items (each with a video and photos) to compare.")
    print(f"{len(items)} items, {sum(len(i['photos']) for i in items.values())} test photos, {len(others)} no-gear photos, {len(both)} photos with all items\n")
    results = []
    for m in a.models.split(","):
        print(f"== {m} ({MODELS.get(m, m)})")
        results.append(run(m, MODELS.get(m, m), items, others, both, [0.55, 0.60, 0.65, 0.70, 0.75, 0.80]))
    print("\n" + "=" * 70)
    for r in results:
        print(f"\n{r['model']}: {r['per_image_s']:.2f} s per photo, enrolment {r['enrol_s']:.0f} s total")
        print(f"  which item is it?  {r['top1']:.0%} correct of {r['n_known']} photos")
        for p, t, g in r["wrong"][:10]:
            print(f"    wrong: {p} is {t}, guessed {g}")
        print("  photo check at each VERIFY_MIN_SIM (want: good high, wrong-gear and no-gear low):")
        for ms, v in r["verify"].items():
            f = lambda x: "  n/a" if x is None else f"{x:5.0%}"
            print(f"    {ms:.2f}  good photos accepted {f(v['good_photos_accepted'])} | wrong gear accepted {f(v['wrong_gear_accepted'])} | no gear accepted {f(v['no_gear_accepted'])}")


if __name__ == "__main__":
    main()
