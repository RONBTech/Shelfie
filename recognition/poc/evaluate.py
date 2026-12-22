# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
#!/usr/bin/env python3
"""Proof of concept: how accurate is Mirage on YOUR equipment, in YOUR photos?

Dataset layout (photograph the real gear, on the real desk/shelf, with a phone):

  dataset/single/<exact catalogue name>/*.jpg      one item per photo (several angles/lighting each)
  dataset/multi/<scene>.jpg + <scene>.json         several items per photo; json = {"Sony FX3": 2, "Sony 24-70mm GM II": 1}

Run (from the recognition/ folder, inside the virtualenv):
  python -m poc.evaluate --dataset poc/dataset --live                  # catalogue from Supabase (needs SUPABASE_* env)
  python -m poc.evaluate --dataset poc/dataset --catalog catalog.json  # or from a saved JSON list
  python -m poc.evaluate --dataset poc/dataset --live --template "{category}: {name}"   # try other label wording

Writes poc/report.md (+ report.json). Folder names must match catalogue names exactly.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from recognizer.catalog import Catalog, load_catalog_file
from recognizer.config import Settings
from recognizer.pipeline import MATCHED, UNCERTAIN, UNRECOGNISED, load_image, scan_multi, scan_single
from recognizer.providers.mirage import MirageProvider

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic"}


def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.1f}% ({n}/{d})" if d else "n/a"


def run_single(root: Path, provider, catalog, s):
    rows = []
    by_name = {i.name: i for i in catalog.items()}
    folder = root / "single"
    if not folder.exists():
        return rows, []
    missing = []
    for class_dir in sorted(p for p in folder.iterdir() if p.is_dir()):
        truth = by_name.get(class_dir.name)
        if truth is None:
            missing.append(class_dir.name)
            continue
        for f in sorted(class_dir.iterdir()):
            if f.suffix.lower() not in IMG_EXT:
                continue
            t = time.perf_counter()
            r = scan_single(load_image(f.read_bytes(), s.max_image_side), provider, catalog, s)
            p = r.predictions[0]
            rows.append(
                {
                    "file": str(f.relative_to(root)),
                    "truth": truth.name,
                    "category": truth.category,
                    "status": p.status,
                    "guess": p.item.name if p.item else None,
                    "confidence": round(p.confidence, 3),
                    "top3": [a.item.name for a in p.alternatives],
                    "top3_probs": [round(a.probability, 3) for a in p.alternatives],
                    "seconds": round(time.perf_counter() - t, 2),
                }
            )
    return rows, missing


def run_multi(root: Path, provider, catalog, s):
    rows = []
    folder = root / "multi"
    if not folder.exists():
        return rows
    for f in sorted(folder.iterdir()):
        if f.suffix.lower() not in IMG_EXT or not f.with_suffix(".json").exists():
            continue
        expected = Counter(json.loads(f.with_suffix(".json").read_text()))
        t = time.perf_counter()
        r = scan_multi(load_image(f.read_bytes(), s.max_image_side), provider, catalog, s)
        got = Counter()
        needs_review = 0
        for p in r.predictions:
            if p.status == MATCHED and p.item:
                got[p.item.name] += p.quantity
            else:
                needs_review += 1
        tp = sum(min(expected[k], got[k]) for k in expected)
        rows.append(
            {
                "file": str(f.relative_to(root)),
                "expected": dict(expected),
                "got": dict(got),
                "needs_review": needs_review,
                "detected_objects": r.detected_objects,
                "exact": got == expected,
                "units_expected": sum(expected.values()),
                "units_correct": tp,
                "units_predicted": sum(got.values()),
                "seconds": round(time.perf_counter() - t, 2),
            }
        )
    return rows


def report(single, multi, missing, args) -> str:
    out = [f"# Recognition PoC report\n\nProvider: `{args.provider}` · label template: `{args.template}` · thresholds from environment/defaults\n"]
    if missing:
        out.append(f"> Skipped folders that don't match a catalogue name: {', '.join(missing)}\n")

    if single:
        n = len(single)
        matched = [r for r in single if r["status"] == MATCHED]
        top1 = sum(r["guess"] == r["truth"] for r in single)
        top3 = sum(r["truth"] in r["top3"] for r in single)
        out += [
            "## Single scan\n",
            f"- Photos: **{n}** across {len(set(r['truth'] for r in single))} models",
            f"- Top-1 accuracy (leading guess, any status): **{pct(top1, n)}**",
            f"- Top-3 (correct model is among the 3 suggestions): **{pct(top3, n)}**",
            f"- Auto-matched: {pct(len(matched), n)}; of those, **correct: {pct(sum(r['guess'] == r['truth'] for r in matched), len(matched))}**  <- the number that matters for trust",
            f"- Sent to manual choice (uncertain): {pct(sum(r['status'] == UNCERTAIN for r in single), n)}; unrecognised: {pct(sum(r['status'] == UNRECOGNISED for r in single), n)}",
            f"- Median time per photo: {statistics.median(r['seconds'] for r in single):.2f}s\n",
            "### By category\n",
            "| Category | Photos | Top-1 | Auto-matched correct |",
            "|---|---|---|---|",
        ]
        cats = defaultdict(list)
        for r in single:
            cats[r["category"] or "-"].append(r)
        for c, rs in sorted(cats.items()):
            m = [r for r in rs if r["status"] == MATCHED]
            out.append(f"| {c} | {len(rs)} | {pct(sum(r['guess'] == r['truth'] for r in rs), len(rs))} | {pct(sum(r['guess'] == r['truth'] for r in m), len(m))} |")
        conf = Counter((r["truth"], r["guess"]) for r in single if r["guess"] != r["truth"])
        if conf:
            out += ["\n### Most common confusions (truth -> guessed)\n"]
            out += [f"- {t} -> {g or '(nothing)'}: {c}x" for (t, g), c in conf.most_common(10)]
        bad = [r for r in single if r["status"] == MATCHED and r["guess"] != r["truth"]]
        out += [f"\n### Confidently wrong ({len(bad)}), the worst failure type\n"]
        out += [f"- `{r['file']}`: said **{r['guess']}** ({r['confidence']}), is **{r['truth']}**" for r in bad] or ["- none"]
        other = [r for r in single if r not in bad and r["guess"] != r["truth"]]
        out += [f"\n### Other misses ({len(other)})\n"]
        out += [f"- `{r['file']}` [{r['status']}]: top3 {list(zip(r['top3'], r['top3_probs']))} | truth: {r['truth']}" for r in other] or ["- none"]

    if multi:
        n = len(multi)
        ue, uc, up = (sum(r[k] for r in multi) for k in ("units_expected", "units_correct", "units_predicted"))
        out += [
            "\n## Multi scan\n",
            f"- Scenes: **{n}**; every model and quantity exactly right: **{pct(sum(r['exact'] for r in multi), n)}**",
            f"- Unit recall: {pct(uc, ue)} · unit precision: {pct(uc, up)}",
            f"- Median time per scene: {statistics.median(r['seconds'] for r in multi):.2f}s\n",
            "| Scene | Expected | Auto-matched | Needs review | Exact |",
            "|---|---|---|---|---|",
        ]
        out += [f"| {r['file']} | {r['expected']} | {r['got']} | {r['needs_review']} | {'yes' if r['exact'] else 'NO'} |" for r in multi]

    if not single and not multi:
        out.append("No photos found. See the layout in the header of poc/evaluate.py.")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default="poc/dataset")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--live", action="store_true", help="read the catalogue from Supabase (SUPABASE_URL / SUPABASE_KEY)")
    src.add_argument("--catalog", help="JSON file: list of {id,name,category}")
    ap.add_argument("--template", default=None, help='label wording sent to the model, e.g. "{category}: {name}"')
    ap.add_argument("--report", default="poc/report.md")
    args = ap.parse_args(argv)

    s = Settings()
    if args.template:
        s.label_template = args.template
    args.template = s.label_template
    catalog = Catalog(s, load_catalog_file(args.catalog)) if args.catalog else Catalog(s)
    provider = MirageProvider()
    args.provider = provider.name

    root = Path(args.dataset)
    single, missing = run_single(root, provider, catalog, s)
    multi = run_multi(root, provider, catalog, s)
    md = report(single, multi, missing, args)
    Path(args.report).write_text(md)
    Path(args.report).with_suffix(".json").write_text(json.dumps({"single": single, "multi": multi}, indent=1))
    print(md)
    print(f"Saved {args.report}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
