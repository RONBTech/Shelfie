# Proof-of-concept results: Cactus Mirage zero-shot (cactus-compute 4.4.0)

Run on 2026-12-20, Linux x86-64 CPU, about 2 s per Mirage call. Mirage works on this platform with `pip install cactus-compute`.

## What was tested

The live catalogue has 17 registered models, each with one reference photo uploaded by staff.
Each reference photo was sent through the real service pipeline in single-scan mode,
and the answer was compared with the model it belongs to. This is a **small sanity check on
reference photos, not an accuracy measurement**. The brief asks for real phone photos of the
gear, which is what `poc/evaluate.py` is for (see below).

| Method | Result |
|---|---|
| `extract()` with the catalogue names as the closed label list | **0 / 17 top-1.** 16 returned "none of these"; 1 returned a wrong, uncertain guess. The correct model usually ranked 10th to 16th of 17, i.e. no better than chance. |
| Same, with `"Category: name"` or `"a photo of a <name>"` label wording | No improvement. Abstain probability 0.97 to 1.00 in the cases inspected. |
| `extract()` with generic labels (camera body, lens, microphone, tripod, ...) | Collapsed to "camera lens" at 0.9+ for nearly everything, including the microphones, tripod and lights. Not usable. |
| `describe()` open-vocabulary detection | Names objects loosely ("camera lens", "battery" correct; the mics became "digital display", the tripod became "bowl", the light became "pen"). |

## What this means

* Mirage cannot identify exact gear models (or even reliably the type of gear) zero-shot. It is a small
  general model (51 M parameters, 2-bit), not a fine-grained product recogniser. The Cactus docs
  make no claim about product recognition either.
* The safety design worked as intended. Mirage almost always said "none of these" instead of guessing,
  so there were **0 confidently wrong answers**. The service returns "not recognised" and the user picks
  by hand. Nothing is silently mislabelled, but the feature gives little help yet.
* Mirage does not document fine-tuning (the Cactus README covers fine-tuning for its Needle and Whistle
  models only), so improving it with the corrected-examples dataset is not an available path.
* Per the plan ("only add another model if testing shows Mirage isn't accurate enough"), the next step is
  a different provider behind the same `VisionProvider` interface. Candidates:
  1. an image-embedding matcher (CLIP/SigLIP class) that compares the photo against the catalogue's
     reference photos and every corrected example collected in `FEEDBACK_DIR`. It runs locally, costs nothing per scan
     and improves as examples accumulate without training;
  2. a hosted multimodal LLM given the catalogue names and reference photos as candidates (strong at product
     recognition, but a per-scan cost and the photos leave your server).

## Still to do before trusting any provider

Photograph the real gear (several angles and lighting each) and run `python -m poc.evaluate`.
Look at "confidently wrong" first: that number must stay near zero.
