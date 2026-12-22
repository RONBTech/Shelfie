# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Use one model to find objects and another to say what they are."""
from __future__ import annotations

from PIL import Image

from .base import Classification, Detection, VisionProvider


class CompositeProvider:
    def __init__(self, detector: VisionProvider, classifier: VisionProvider):
        self.detector, self.classifier = detector, classifier
        self.name = f"{classifier.name}+{detector.name}"

    def classify(self, image: Image.Image, labels: list[str], ids: list[str] | None = None) -> Classification:
        return self.classifier.classify(image, labels, ids)

    def detect(self, image: Image.Image) -> list[Detection]:
        return self.detector.detect(image)
