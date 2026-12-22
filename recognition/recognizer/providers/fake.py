# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Deterministic provider for tests: scripted answers instead of a model."""
from __future__ import annotations

from PIL import Image

from .base import Classification, Detection


class FakeProvider:
    name = "fake"

    def __init__(self, detections=None, classify_fn=None):
        self._detections = detections or []
        self._classify_fn = classify_fn or (lambda image, labels: Classification({l: 0.0 for l in labels}, 1.0))
        self.classify_calls = 0

    def classify(self, image: Image.Image, labels: list[str], ids: list[str] | None = None) -> Classification:
        self.classify_calls += 1
        return self._classify_fn(image, labels)

    def detect(self, image: Image.Image) -> list[Detection]:
        return list(self._detections)
