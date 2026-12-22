# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Image-embedding matcher: compares the gear in a photo with stored views of each catalogue item.

No training. Each registered item gets reference fingerprints (from its enrolment video, its catalogue photo).
Both sides look at the device only: a detector (owl.py) finds it and it is cut out, so the person holding it and the
room behind it are not part of any fingerprint. A photo is matched object by object; the one most like enrolled gear counts.
Model: DINOv2-base (self-supervised ViT, good at 'same object' matching), on the GPU if there is one (compute.py). Change with EMBED_MODEL.
"""
from __future__ import annotations

import hashlib
import os
import threading
from collections import OrderedDict

import numpy as np
from PIL import Image

from ..compute import device
from ..store import SCENE, ReferenceStore
from .base import Classification, Detection

MODEL_NAME = os.getenv("EMBED_MODEL", "facebook/dinov2-base")  # benchmarked on real gear: base found the right item far more often than small; large was slower and no better
SIZE = 224
TEMPERATURE = 0.08  # softer: similar-looking items end up close in probability, so they are flagged uncertain
# Set from real photos with the device cut out: the right gear scored 0.83 on average, the closest other gear 0.71.
ABSTAIN_FULL = 0.62  # best similarity at/below this -> certainly "none of these"
ABSTAIN_NONE = 0.76  # at/above this -> no abstain mass
CROP_PAD = 0.06
MIN_AREA, MAX_AREA = 0.01, 0.9  # a box smaller than 1% of the photo is a detail; one that fills it is the scene
MAX_OBJECTS = 6
REMEMBER = 64  # photos whose fingerprints are kept: one photo is scanned, then checked again for every item taken with it


def turned(images: list[Image.Image]) -> list[Image.Image]:
    """Each image at 90, 180 and 270 degrees. People photograph gear at any angle, but the model is not rotation-proof and an
    enrolment video shows the item only a few ways up. Turning the references costs time once, not on every scan."""
    return [im.transpose(t) for im in images for t in (Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_270)]


def cut_out(img: Image.Image, box, pad: float = CROP_PAD) -> Image.Image:
    """The box plus a little margin. Marked so nobody looks for objects inside it again."""
    w, h = img.size
    bw, bh = (box[2] - box[0]) * w, (box[3] - box[1]) * h
    out = img.crop((max(0, int(box[0] * w - bw * pad)), max(0, int(box[1] * h - bh * pad)),
                    min(w, int(box[2] * w + bw * pad)), min(h, int(box[3] * h + bh * pad))))
    out.info["shelfie_object"] = True
    return out


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy
    return ix * iy / union if union > 0 else 0.0


def device_boxes(found: list[Detection], limit: int = MAX_OBJECTS) -> list[Detection]:
    """Plausible devices, best first, without near-duplicates."""
    kept: list[Detection] = []
    for d in sorted(found, key=lambda d: d.score, reverse=True):
        area = (d.box[2] - d.box[0]) * (d.box[3] - d.box[1])
        if MIN_AREA <= area <= MAX_AREA and all(_iou(d.box, k.box) < 0.5 for k in kept):
            kept.append(d)
        if len(kept) >= limit:
            break
    return kept


class Embedder:
    def __init__(self, model_name: str = MODEL_NAME):
        self.model_name = model_name
        # What the saved fingerprints were made with. A new tag sets old ones aside; they are rebuilt from the saved frames.
        self.tag = model_name + "#device-lb224"
        self._model = self._proc = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            import torch  # noqa: F401  (imported lazily: tests and the PoC --help don't need it)
            from transformers import AutoImageProcessor, AutoModel

            self._proc = AutoImageProcessor.from_pretrained(self.model_name)
            self._device = device()
            self._model = AutoModel.from_pretrained(self.model_name).eval().to(self._device)
            self._fill = tuple(int(255 * m) for m in self._proc.image_mean)

    def _square(self, im: Image.Image) -> Image.Image:
        """Fit the whole image into a square (no cropping). The model's own preparation cuts the centre square out,
        which drops both ends of a lens held upright or a camera seen from the side."""
        im = im.convert("RGB")
        im.thumbnail((SIZE, SIZE), Image.BICUBIC)
        sq = Image.new("RGB", (SIZE, SIZE), self._fill)
        sq.paste(im, ((SIZE - im.width) // 2, (SIZE - im.height) // 2))
        return sq

    def embed(self, images: list[Image.Image]) -> np.ndarray:
        import torch

        with self._lock:
            self._load()
            out = []
            for i in range(0, len(images), 8):
                batch = [self._square(im) for im in images[i : i + 8]]
                with torch.no_grad():
                    inp = self._proc(images=batch, return_tensors="pt", do_resize=False, do_center_crop=False).to(self._device)
                    h = self._model(**inp).last_hidden_state
                out.append(torch.nn.functional.normalize(h[:, 0], dim=1).cpu())  # the global token
            return torch.cat(out).numpy().astype(np.float32)


class EmbeddingProvider:
    name = "dinov2-reference-matcher"

    def __init__(self, store: ReferenceStore, embedder: Embedder | None = None, finder=None):
        self.store = store
        self.embedder = embedder or Embedder()
        self.finder = finder  # finds devices and hands (owl.py); None: photos are used whole
        self._seen: OrderedDict[tuple, np.ndarray] = OrderedDict()  # photo -> fingerprints of the objects in it
        self._seen_lock = threading.Lock()
        if embedder is None:
            self.reset = store.use_model(self.embedder.tag)  # True: old fingerprints were from another model and were set aside

    # --- what in a photo is gear ---
    def objects(self, image: Image.Image) -> list[Image.Image]:
        """The devices in a photo, cut out. A piece already cut out, or a photo with no device found, is used as it is."""
        if self.finder is None or image.info.get("shelfie_object"):
            return [image]
        devices, _ = self.finder.find(image)
        return [cut_out(image, d.box) for d in device_boxes(devices)] or [image]

    def fingerprints(self, image: Image.Image) -> np.ndarray:
        """One fingerprint per object in the photo. Remembered for the exact same picture, so nothing about the answer can
        change: only what the photo shows is kept, and it is compared with the enrolled gear afresh every time."""
        rgb = image.convert("RGB")
        key = (hashlib.sha256(rgb.tobytes()).digest(), rgb.size, bool(image.info.get("shelfie_object")))
        with self._seen_lock:
            if key in self._seen:
                self._seen.move_to_end(key)
                return self._seen[key]
        vecs = self.embedder.embed(self.objects(image))
        with self._seen_lock:
            self._seen[key] = vecs
            while len(self._seen) > REMEMBER:
                self._seen.popitem(last=False)
        return vecs

    def object_similarities(self, image: Image.Image, ids: list[str]) -> list[dict[str, float]]:
        """For each object in the photo: its best similarity to each item's views (items without views left out).
        Objects that look more like the hands and rooms seen while enrolling than like any gear are dropped."""
        refs = self.store.vectors(list(ids))
        if not refs:
            return []
        scene = self.store.vectors([SCENE]).get(SCENE)
        out = []
        for q in self.fingerprints(image):
            sims = {i: float(np.max(v @ q)) for i, v in refs.items()}
            if scene is not None and float(np.max(scene @ q)) > max(sims.values()):
                continue
            out.append(sims)
        return out

    def similarities(self, image: Image.Image, ids: list[str]) -> dict[str, float]:
        """Best similarity of anything in the photo to each item (items without views are left out)."""
        per = self.object_similarities(image, ids)
        return {i: max(p[i] for p in per) for i in per[0]} if per else {}

    def classify(self, image: Image.Image, labels: list[str], ids: list[str] | None = None) -> Classification:
        if not ids:
            raise ValueError("EmbeddingProvider needs catalogue ids")
        zero = {l: 0.0 for l in labels}
        per = self.object_similarities(image, list(ids))
        if not per:
            return Classification(zero, 1.0, background=bool(self.store.vectors(list(ids))))
        scores = max(per, key=lambda p: max(p.values()))  # the object that looks most like enrolled gear is what was scanned
        best = max(scores.values())
        ex = {i: np.exp((s - best) / TEMPERATURE) for i, s in scores.items()}
        z = sum(ex.values())
        abstain = float(np.clip((ABSTAIN_NONE - best) / (ABSTAIN_NONE - ABSTAIN_FULL), 0.0, 1.0))
        probs = {l: (ex[i] / z) * (1.0 - abstain) if i in ex else 0.0 for l, i in zip(labels, ids)}
        return Classification(probs, abstain)

    def detect(self, image):
        if self.finder is None:
            return []
        return self.finder.find(image)[0]


# --- enrolment: which box in each frame is the item being turned around ---
def held_device(frames: list[Image.Image], finder, embed) -> tuple[list[Image.Image], list[Image.Image], list[Image.Image]]:
    """(the frames used, the item cut out of each, other things seen around it).

    The item is the thing that is in every frame: each frame's likely devices are compared with what the frames agree on,
    so a chair or a bag that the detector also likes is not taken for the item. Boxes held in a hand come first.
    The other things (furniture, bags, the floor) are kept as examples of what is not gear. Frames with nothing found are skipped."""
    found = []  # per frame: (candidates, everything else found)
    for f in frames:
        devices, hands = finder.find(f)
        boxes = device_boxes(devices, MAX_OBJECTS)
        held = lambda d: any(_touches(d.box, h.box) for h in hands)  # noqa: E731
        cands = sorted(boxes[:3], key=lambda d: (not held(d), -d.score))
        found.append((cands, boxes))
    used = [(f, c, b) for f, (c, b) in zip(frames, found) if c]
    if not used:
        return [], [], []
    vecs = [embed([cut_out(f, d.box) for d in c]) for f, c, _ in used]
    centre = np.stack([v[0] for v in vecs]).mean(0)
    centre /= np.linalg.norm(centre) or 1.0
    kept, crops, others = [], [], []
    for (f, c, boxes), v in zip(used, vecs):
        item = c[int(np.argmax(v @ centre))]
        kept.append(f)
        crops.append(cut_out(f, item.box))
        others += [cut_out(f, d.box) for d in boxes if _iou(d.box, item.box) < 0.05 and not _overlaps(d.box, item.box, 0.2)]
    return kept, crops, others


def _touches(a, b, gap: float = 0.03) -> bool:
    return not (a[2] + gap < b[0] or b[2] + gap < a[0] or a[3] + gap < b[1] or b[3] + gap < a[1])


def _overlaps(a, b, share: float) -> bool:
    """More than `share` of box a lies inside box b."""
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1])
    return area > 0 and inter / area > share
