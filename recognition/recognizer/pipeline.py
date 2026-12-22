# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Single and multi-item scans on top of any VisionProvider.

Rules this module enforces no matter which model sits underneath:
  * results are always rows of the catalogue; the model's free text is never returned as a product
  * low confidence becomes "uncertain" (with ranked alternatives) or "unrecognised", never a forced guess
  * identical models are grouped and counted
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

from PIL import Image, ImageOps

from .catalog import Catalog, CatalogItem, build_labels
from .config import Settings
from .providers.base import Detection, VisionProvider

MATCHED, UNCERTAIN, UNRECOGNISED = "matched", "uncertain", "unrecognised"


@dataclass
class Alternative:
    item: CatalogItem
    probability: float


@dataclass
class Prediction:
    """One recognised thing (a single photo, or a group of identical crops)."""

    status: str
    item: CatalogItem | None  # best guess; set for matched, and for uncertain as the leading candidate
    confidence: float
    quantity: int = 1
    alternatives: list[Alternative] = field(default_factory=list)
    boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    group_ids: list[str] = field(default_factory=list)  # every catalogue id that counts as the same gear
    background: bool = False  # what was looked at is the room, not gear


@dataclass
class ScanResult:
    mode: str
    provider: str
    predictions: list[Prediction]
    detected_objects: int = 0  # multi mode: how many crops were classified
    skipped_objects: int = 0


def load_image(data: bytes, max_side: int) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img).convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side))
    return img


def _merge_groups(ranked, groups: dict[str, str]):
    """Interchangeable items (same group) become one candidate: probabilities add up, the best-looking member represents it."""
    if not groups:
        return ranked, {}
    members: dict[str, list[str]] = {}
    for item, _ in ranked:
        if item.id in groups:
            members.setdefault(groups[item.id], []).append(item.id)
    seen, out = set(), []
    for item, p in ranked:  # ranked is sorted high to low, so the first member seen is the best one
        g = groups.get(item.id)
        if g is None:
            out.append((item, p))
        elif g not in seen:
            seen.add(g)
            out.append((item, sum(q for it, q in ranked if groups.get(it.id) == g)))
    out.sort(key=lambda t: t[1], reverse=True)
    return out, members


def classify_image(img: Image.Image, provider: VisionProvider, catalog: Catalog, s: Settings, groups: dict[str, str] | None = None) -> Prediction:
    labels = build_labels(catalog.items(), s.label_template)
    if not labels:
        return Prediction(UNRECOGNISED, None, 0.0)

    c = provider.classify(img, list(labels.keys()), [i.id for i in labels.values()])
    ranked = sorted(((labels[l], float(p)) for l, p in c.probabilities.items() if l in labels), key=lambda t: t[1], reverse=True)
    if not ranked:
        return Prediction(UNRECOGNISED, None, 0.0, background=c.background)

    groups = groups or {}
    ranked, members = _merge_groups(ranked, groups)
    alternatives = [Alternative(i, p) for i, p in ranked[:3]]
    top_item, top_p = ranked[0]
    gids = members.get(groups.get(top_item.id), [top_item.id]) if top_item.id in groups else [top_item.id]
    second_p = ranked[1][1] if len(ranked) > 1 else 0.0

    # the model said "none of these" and has no real candidate
    if top_p < s.unknown_max_prob and c.abstain >= top_p:
        return Prediction(UNRECOGNISED, None, top_p, alternatives=alternatives, background=c.background)
    if top_p >= s.match_min_prob and (top_p - second_p) >= s.match_min_margin and top_p > c.abstain:
        return Prediction(MATCHED, top_item, top_p, alternatives=alternatives, group_ids=gids)
    return Prediction(UNCERTAIN, top_item, top_p, alternatives=alternatives, group_ids=gids)


def scan_single(img: Image.Image, provider: VisionProvider, catalog: Catalog, s: Settings, groups: dict[str, str] | None = None) -> ScanResult:
    return ScanResult("single", provider.name, [classify_image(img, provider, catalog, s, groups)], detected_objects=1)


def _iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _area(b) -> float:
    return (b[2] - b[0]) * (b[3] - b[1])


def _share_inside(a, b) -> float:
    """How much of box a lies inside box b (0 to 1)."""
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1])
    return inter / area if area > 0 else 0.0


def select_detections(dets: list[Detection], s: Settings, nms_iou: float = 0.6, min_area: float = 0.004, min_score: float | None = None) -> tuple[list[Detection], int]:
    """Drop weak / tiny / whole-frame boxes and near-duplicates. Returns (kept, number skipped)."""
    floor = s.detect_min_score if min_score is None else min_score
    candidates = [
        d
        for d in sorted(dets, key=lambda d: d.score, reverse=True)
        if d.score >= floor
        and (d.box[2] - d.box[0]) * (d.box[3] - d.box[1]) >= min_area
        and (d.box[2] - d.box[0]) * (d.box[3] - d.box[1]) <= 0.92  # the whole frame is the scene, not an object
    ]
    kept: list[Detection] = []
    for d in candidates:
        if all(_iou(d.box, k.box) < nms_iou for k in kept):
            kept.append(d)
        if len(kept) >= s.max_objects:
            break
    return kept, len(dets) - len(kept)


def crop(img: Image.Image, box: tuple[float, float, float, float], pad: float = 0.08) -> Image.Image:
    w, h = img.size
    bw, bh = (box[2] - box[0]) * w, (box[3] - box[1]) * h
    x1 = max(0, int(box[0] * w - bw * pad))
    y1 = max(0, int(box[1] * h - bh * pad))
    x2 = min(w, int(box[2] * w + bw * pad))
    y2 = min(h, int(box[3] * h + bh * pad))
    out = img.crop((x1, y1, x2, y2))
    out.info["shelfie_object"] = True  # already one object: the matcher must not look for objects inside it again
    return out


def detector_floor(provider, s: Settings) -> float | None:
    """Each detector scores on its own scale: use its own lowest useful score when it has one."""
    det = getattr(provider, "detector", provider)
    return getattr(det, "min_score", None)


def scan_multi(img: Image.Image, provider: VisionProvider, catalog: Catalog, s: Settings, groups: dict[str, str] | None = None) -> ScanResult:
    dets, skipped = select_detections(provider.detect(img), s, min_score=detector_floor(provider, s))
    det = getattr(provider, "detector", provider)
    sure = getattr(det, "sure_score", 0.0)  # below this a box is listed only if it is recognised: faint boxes are mostly the room
    key = lambda p: (groups or {}).get(p.item.id, p.item.id)  # noqa: E731
    looked = []  # (box, prediction), strongest box first
    for d in dets:
        p = classify_image(crop(img, d.box), provider, catalog, s, groups)
        p.boxes = [d.box]
        looked.append((d, p))
    matched = [(d, p) for d, p in looked if p.status == MATCHED and p.item]
    # A box around two different recognised things is the group, not one more item (parts of one thing don't count).
    matched = [(d, p) for d, p in matched if len({key(q) for e, q in matched if e is not d and _share_inside(e.box, d.box) >= 0.8}) < 2]

    # A small box almost entirely on other recognised gear is a part of it (a dial, a grip), even if it resembles something else.
    def part_of_other(d, p) -> bool:
        return any(key(q) != key(p) and _area(e.box) > _area(d.box) and _share_inside(d.box, e.box) >= 0.8 for e, q in matched)

    grouped: dict[str, Prediction] = {}
    for d, p in matched:
        if part_of_other(d, p):
            skipped += 1
            continue
        g = grouped.get(key(p))
        if g is None:
            grouped[key(p)] = p
        elif any(_share_inside(d.box, b) >= 0.3 or _share_inside(b, d.box) >= 0.3 for b in g.boxes):
            skipped += 1  # on, or around, a box already counted as this gear: the same thing boxed twice (its lens, its body)
        else:
            g.quantity += 1
            g.confidence = min(g.confidence, p.confidence)  # a group is only as sure as its weakest crop
            g.boxes.append(d.box)

    found = [b for g in grouped.values() for b in g.boxes]
    loose: list[Prediction] = []  # uncertain / unrecognised crops are never merged: each needs its own decision
    for d, p in looked:
        if p.status == MATCHED and p.item:
            continue
        hidden = (
            p.background  # the room, a hand, the floor
            or (p.status == UNRECOGNISED and d.score < sure)  # a faint box nobody recognises: mostly the room as well
            # A weaker guess at gear that was already matched is almost always the same object boxed twice
            # (a lens, a grip, part of the body). Don't list it. A real second unit can be added with +.
            or (p.item and key(p) in grouped)
            # Something unrecognised that lies largely on matched gear is a piece of that gear, not another item.
            or (not p.item and any(_share_inside(d.box, b) >= 0.4 for b in found))
        )
        if hidden:
            skipped += 1
        else:
            loose.append(p)

    ordered = sorted(grouped.values(), key=lambda p: (-p.quantity, -p.confidence)) + loose
    return ScanResult("multi", provider.name, ordered, detected_objects=len(dets), skipped_objects=skipped)


def scan(mode: str, data: bytes, provider: VisionProvider, catalog: Catalog, s: Settings, groups: dict[str, str] | None = None) -> ScanResult:
    img = load_image(data, s.max_image_side)
    return (scan_multi if mode == "multi" else scan_single)(img, provider, catalog, s, groups)


def verify_gear(
    images: list[Image.Image],
    expected: list[str],
    s: Settings,
    similarity,
    groups: dict[str, str] | None = None,
    has_references=lambda equipment_id: True,
) -> dict[str, bool | None]:
    """Do these photos show the given gear? True = seen, False = not seen, None = can't tell (no reference views yet).

    Used for condition photos: whoever takes or returns gear has to photograph the gear itself.
    `similarity(image)` returns one entry per object found in the photo: how much that object looks like each item that has
    reference views (0 to 1). The gear counts as seen when the object most like it looks enough like it (VERIFY_MIN_SIM) and
    not clearly more like some other item (VERIFY_MARGIN). Each item is judged on its own object, so several items in one
    photo all count.
    Gear marked as the same shares a score.
    """
    groups = groups or {}
    key = lambda i: groups.get(i, i)  # noqa: E731
    result: dict[str, bool | None] = {e: (False if has_references(e) else None) for e in expected}

    def own(sims: dict[str, float], e: str) -> float:
        return max((v for i, v in sims.items() if key(i) == key(e)), default=0.0)

    def seen(objects: list[dict[str, float]], e: str) -> bool:
        """The object that looks most like the gear must look enough like it, and not clearly more like other gear.
        Only that object counts, so a small part of one camera that happens to resemble another can't vouch for it."""
        if not objects:
            return False
        sims = max(objects, key=lambda o: own(o, e))
        other = max((v for i, v in sims.items() if key(i) != key(e)), default=0.0)
        return own(sims, e) >= s.verify_min_sim and own(sims, e) >= other - s.verify_margin

    for img in images:
        pending = [e for e, v in result.items() if v is False]
        if not pending:
            break
        objects = similarity(img)
        for e in pending:
            if seen(objects, e):
                result[e] = True
    return result
