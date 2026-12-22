# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""The only interface the rest of the service knows about. Swap the vision model by writing
another class with these two methods (see mirage.py / fake.py)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from PIL import Image


@dataclass
class Detection:
    """One object found in a photo. Box is normalised to 0..1, (x1, y1, x2, y2)."""

    box: tuple[float, float, float, float]
    score: float
    name: str = ""  # the detector's own free-text guess; used for debugging only, never as a result


@dataclass
class Classification:
    """Scores over the candidate labels you passed in.

    `probabilities` has one entry per candidate label. `abstain` is the probability mass the model
    put on "none of these" (so confident-but-wrong answers can be told apart from "I don't know").
    """

    probabilities: dict[str, float]
    abstain: float = 0.0
    background: bool = False  # nothing in the photo looks like gear at all (only hands, furniture, floor)


class VisionProvider(Protocol):
    name: str

    def classify(self, image: Image.Image, labels: list[str], ids: list[str] | None = None) -> Classification:
        """`ids[i]` is the catalogue id behind `labels[i]` (providers that match against stored
        reference images use it; text-label providers like Mirage ignore it)."""
        ...

    def detect(self, image: Image.Image) -> list[Detection]: ...
