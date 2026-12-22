# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Cactus Mirage provider (pretrained, no fine-tuning).

Verified against cactus-compute 4.4.0 on Linux x86-64 CPU (~2 s per call):
  describe(img, sections=["objects"], fields=["bbox","score"]) -> {"objects":[{id,name,bbox,score}]}
      bbox = [x1, y1, x2, y2] on a 0..1000 scale
  extract(img, {"f": {"enum": [...]}}) -> {"form": {"f": {"value": str|None, "probabilities": {label: p, "-": p}}}}
      "-" is Mirage's built-in "none of these" option.
"""
from __future__ import annotations

import threading

from PIL import Image

from .base import Classification, Detection

ABSTAIN_KEY = "-"


class MirageProvider:
    name = "cactus-mirage"

    def __init__(self) -> None:
        self._model = None
        self._lock = threading.Lock()  # the native engine is not documented as thread-safe

    def _get(self):
        if self._model is None:
            import cactus  # imported lazily so tests and the PoC --help work without the engine

            self._model = cactus.Mirage()
        return self._model

    def classify(self, image: Image.Image, labels: list[str], ids: list[str] | None = None) -> Classification:
        with self._lock:
            result = self._get().extract(image, {"item": {"enum": labels}})
        probs = ((result.get("form") or {}).get("item") or {}).get("probabilities") or {}
        return Classification(
            probabilities={label: float(probs.get(label, 0.0)) for label in labels},
            abstain=float(probs.get(ABSTAIN_KEY, 0.0)),
        )

    def detect(self, image: Image.Image) -> list[Detection]:
        with self._lock:
            result = self._get().describe(image, sections=["objects"], fields=["bbox", "score"])
        found: list[Detection] = []
        for obj in result.get("objects") or []:
            bbox = obj.get("bbox")
            if not bbox or len(bbox) != 4:
                continue
            x1, y1, x2, y2 = (max(0.0, min(1000.0, float(v))) / 1000.0 for v in bbox)
            if x2 <= x1 or y2 <= y1:
                continue
            found.append(Detection(box=(x1, y1, x2, y2), score=float(obj.get("score") or 0.0), name=str(obj.get("name") or "")))
        return found
