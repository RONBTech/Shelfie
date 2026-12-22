# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Where the models run: an NVIDIA GPU when PyTorch can use one, otherwise the CPU.

AI_DEVICE=cpu (or cuda, cuda:1) overrides the choice. A GPU that PyTorch sees but can't run on (too old for this
PyTorch build, out of memory, a broken driver) falls back to the CPU instead of breaking scans.
Fingerprints are computed in full precision on both, so they stay comparable when a server gains or loses a GPU.
"""
from __future__ import annotations

import logging
import os
import threading

_lock = threading.Lock()
_chosen: str | None = None
log = logging.getLogger("shelfie.ai")


def device() -> str:
    global _chosen
    with _lock:
        if _chosen is None:
            _chosen = _pick()
            log.warning("AI models run on %s", _chosen)
        return _chosen


def _pick() -> str:
    import torch

    want = os.getenv("AI_DEVICE", "auto").strip().lower()
    if want == "cpu":
        return "cpu"
    if want == "auto" and not torch.cuda.is_available():
        return "cpu"
    dev = "cuda" if want == "auto" else want
    try:
        (torch.ones(8, device=dev) * 2).sum().item()  # the card really runs this build's code
        return dev
    except Exception as exc:  # noqa: BLE001
        log.warning("GPU %s is not usable (%s); using the CPU", dev, exc)
        return "cpu"


def describe() -> str:
    """For /health: what the models run on, e.g. 'cuda (NVIDIA GeForce GTX 1650)' or 'cpu'."""
    d = device()
    if d.startswith("cuda"):
        import torch

        return f"{d} ({torch.cuda.get_device_name(torch.device(d))})"
    return d
