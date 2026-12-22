# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Finds the gear in a photo: an open-vocabulary detector (OWL-ViT) asked for devices, and for hands.

Everything else in recognition looks at what this finds, not at the whole photo, so the person holding the gear and the
room behind it don't end up in an item's fingerprint. OWL-ViT base/32 runs in about 0.6 s on a laptop CPU and needs no
training: it is told in words what to look for. It runs on the GPU when there is one (compute.py). It finds the device; telling one device from another is the matcher's job.
"""
from __future__ import annotations

import os
import threading

from PIL import Image

from ..compute import device
from .base import Detection

MODEL_NAME = os.getenv("DETECT_MODEL", "google/owlvit-base-patch32")
# Generic words find gear better than product names (the detector has never heard of an "FX3").
DEVICE_WORDS = ["camera", "camera lens", "battery", "electronic device", "gadget", "microphone", "tripod", "light", "bag"]
HAND_WORDS = ["hand"]
MIN_SCORE = 0.05  # OWL-ViT scores run low; the matcher decides what a box is, this only has to not miss it
SURE_SCORE = 0.15  # a box this strong is surely some object, so it is listed in a multi scan even when nobody enrolled it


class OwlDetector:
    name = "owlvit"
    min_score = MIN_SCORE
    sure_score = SURE_SCORE

    def __init__(self, model_name: str = MODEL_NAME, words: list[str] | None = None):
        self.model_name = model_name
        self.words = list(words or DEVICE_WORDS)
        self._prompts = self.words + HAND_WORDS
        self._model = self._proc = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            from transformers import OwlViTForObjectDetection, OwlViTProcessor

            self._proc = OwlViTProcessor.from_pretrained(self.model_name)
            self._device = device()
            model = OwlViTForObjectDetection.from_pretrained(self.model_name).eval().to(self._device)
            self._read_words(model)
            self._model = model

    def _read_words(self, model):
        """The words are the same for every photo, so the model reads them once instead of on every scan."""
        import torch

        t = self._proc(text=[self._prompts], return_tensors="pt").to(self._device)
        with torch.no_grad():
            w = model.owlvit.get_text_features(input_ids=t["input_ids"], attention_mask=t["attention_mask"])
        w = getattr(w, "pooler_output", w)  # newer transformers wrap the result
        self._words = (w / w.norm(dim=-1, keepdim=True)).unsqueeze(0)
        self._real = (t["input_ids"][:, 0] > 0).unsqueeze(0)

    def _look(self, image: Image.Image):
        """The same steps as the model's own forward(), minus reading the words again."""
        import torch
        from transformers.models.owlvit.modeling_owlvit import OwlViTObjectDetectionOutput

        px = self._proc(images=image.convert("RGB"), return_tensors="pt")["pixel_values"].to(self._device)
        with torch.no_grad():
            grid = self._model.image_embedder(pixel_values=px)[0]
            feats = grid.reshape(grid.shape[0], -1, grid.shape[-1])
            return OwlViTObjectDetectionOutput(logits=self._model.class_predictor(feats, self._words, self._real)[0],
                                               pred_boxes=self._model.box_predictor(feats, grid))

    def find(self, image: Image.Image) -> tuple[list[Detection], list[Detection]]:
        """(devices, hands) in the photo. Boxes are 0..1, best first."""
        import torch

        prompts = self._prompts
        with self._lock:
            self._load()
            out = self._look(image)
            r = self._proc.post_process_grounded_object_detection(out, threshold=self.min_score, target_sizes=torch.tensor([image.size[::-1]], device=self._device))[0]
            r = {k: v.cpu() for k, v in r.items() if hasattr(v, "cpu")}
        w, h = image.size
        devices, hands = [], []
        for box, score, label in zip(r["boxes"].tolist(), r["scores"].tolist(), r["labels"].tolist()):
            x1, y1, x2, y2 = (max(0.0, min(1.0, v)) for v in (box[0] / w, box[1] / h, box[2] / w, box[3] / h))
            if x2 <= x1 or y2 <= y1:
                continue
            word = prompts[int(label)]
            (hands if word in HAND_WORDS else devices).append(Detection((x1, y1, x2, y2), float(score), word))
        devices.sort(key=lambda d: d.score, reverse=True)
        hands.sort(key=lambda d: d.score, reverse=True)
        return devices, hands

    def detect(self, image: Image.Image) -> list[Detection]:
        return self.find(image)[0]
