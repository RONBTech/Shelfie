# Shelfie equipment recognition service

Suggests which **registered** gear is in a photo. It never creates products, never changes stock and
never checks anything out: the website's Scan screen shows the suggestions, the person confirms,
and the existing Take flow does the rest.

**Most people don't run this folder directly.** `selfhost/install.sh` mounts it inside the Shelfie server
(choose "AI scan" in the installer). This README is for developers.

Pretrained Cactus Mirage alone did not pass the proof of concept for exact model identification
(`POC_RESULTS.md`). The default is now device-first matching:

1. **Find the gear.** OWL-ViT, an open-vocabulary detector asked for devices and hands, boxes the gear in
   every enrolment frame, scan and condition photo.
2. **Enrol the item, not the scene.** In an enrolment video the item is the box held in a hand that every
   frame agrees on. Only that box is fingerprinted (DINOv2-base, letterboxed so long lenses keep both ends).
   Other boxes in the frames (chairs, bags, floor) are stored as not-gear examples.
3. **Match object by object.** A photo's objects are compared one by one; objects that look more like the
   not-gear examples than like any item are ignored. The photo check passes when one object is the gear.

Measured on real handheld photos with `benchmark/run.py`: right item in single scans went from 14/17 to
16/17, and two cameras in one photo went from never both found to found every time. The pipeline, API,
feedback collection and evaluation harness are model-agnostic.

## Layout

| Path | Purpose |
|---|---|
| `recognizer/providers/base.py` | `VisionProvider` interface: `classify(image, labels)` and `detect(image)` |
| `recognizer/providers/owl.py` | OWL-ViT detector: finds the gear (and hands) in a photo |
| `recognizer/providers/embedding.py` | DINOv2 reference matcher (default classifier); picks the held item in enrolment frames |
| `recognizer/providers/mirage.py` | Cactus Mirage (optional, `PROVIDER=mirage`; needs `pip install cactus-compute`) |
| `recognizer/frames.py`, `store.py` | Enrolment video to reference frames; reference storage and interchangeable-gear groups |
| `recognizer/catalog.py` | Catalogue from Supabase, cached (`CATALOG_TTL_SECONDS`), the only answer vocabulary |
| `recognizer/pipeline.py` | Single scan, multi scan (detect, filter, crop, classify, group, count), confidence rules |
| `recognizer/server.py` | `/scan`, `/feedback`, `/health`, `/enroll`, `/groups`; CORS allow-list, size cap, rate limit |
| `recognizer/feedback.py` | Saves corrected examples to `FEEDBACK_DIR/<date>/<id>.jpg + .json` |
| `poc/evaluate.py` | Accuracy report from your own labelled photos |
| `tests/` | Unit and API tests (no model needed) |

## Run on its own (developers)

```bash
cd recognition
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill SUPABASE_URL / SUPABASE_KEY, then: set -a; . ./.env; set +a
uvicorn recognizer.server:create_app --factory --host 0.0.0.0 --port 8000
pytest -q
```

Try it from a phone or laptop on the same network by opening the site (served from `localhost` or a
private address) with `?scan_api=http://<this-machine>:8000`. That override is remembered locally and is
ignored on any public hostname.

## Deploy

Vercel (where the site lives) cannot host this: it runs PyTorch models. Run it on any small
server or container host with a persistent disk for `FEEDBACK_DIR`, using the `Dockerfile` here (CPU is
enough, 1 to 4 s per photo), behind HTTPS (an HTTPS site cannot call an HTTP service). Then set
`RECOGNITION_API_URL` in `config.js`. While it is empty the Scan button stays hidden.

The service is open to anyone who can reach it, like the rest of the site. It has an Origin allow-list,
a 10 MB image cap and a per-IP rate limit, but no login.

## Behaviour rules (enforced in `pipeline.py`, covered by tests)

* Every result is a catalogue row. A label the model invents is ignored.
* Confident and clearly ahead of the runner-up: `matched`. Otherwise `uncertain` (top 3 offered) or
  `unrecognised`. The model's own "none of these" is respected.
* Multi scan: weak, tiny, whole-frame and overlapping boxes are dropped; each crop is classified on
  its own; identical matched models are grouped with a quantity; uncertain crops are never merged.
* Thresholds are in `.env.example`. Calibrate them with the PoC; the defaults are untuned guesses.

## Measuring accuracy (the milestone)

```
poc/dataset/single/<exact catalogue name>/*.jpg        one item per photo
poc/dataset/multi/<scene>.jpg + <scene>.json           {"Sony FX3": 2, "Sony 24-70mm GM II": 1}
python -m poc.evaluate --dataset poc/dataset --live    # writes poc/report.md
python -m poc.evaluate --dataset poc/dataset --live --template "{category}: {name}"   # compare label wording
```

The report gives top-1 / top-3 accuracy, how often it auto-matches and how often that is right,
the "confidently wrong" list, confusions, per-category results, multi-scene count accuracy and timing.

## Feedback dataset

When a person corrects a scan (changes a model, adds or removes a row, or resolves an uncertain one),
the website sends the photo and the predicted vs confirmed lists to `/feedback`. No names or personal
data are sent. Correct scans are not saved. Use the saved folders as extra evaluation images
(and as reference examples if you move to an embedding matcher).
