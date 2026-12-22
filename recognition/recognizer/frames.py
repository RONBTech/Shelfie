# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Turn an enrolment video (someone turning the item around) into a handful of good reference frames."""
from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

CANDIDATES = 48
MAX_SIDE = 640


class VideoError(Exception):
    pass


@dataclass
class FrameReport:
    duration: float = 0.0
    candidates: int = 0
    sharp: int = 0
    selected: int = 0
    warnings: list[str] = field(default_factory=list)


def _run(cmd: list[str], timeout: int = 120) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise VideoError("ffmpeg is not installed on the recognition server.") from e
    except subprocess.TimeoutExpired as e:
        raise VideoError("The video took too long to process.") from e
    if r.returncode != 0:
        raise VideoError("That video could not be read. Try recording it again.")
    return r.stdout


def duration_of(path: Path) -> float:
    out = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", str(path)], 30)
    try:
        return float(json.loads(out)["format"]["duration"])
    except Exception as e:
        raise VideoError("That doesn't look like a video file.") from e


def sharpness(im: Image.Image) -> float:
    g = np.asarray(im.convert("L").resize((320, int(320 * im.height / im.width) or 1)), dtype=np.float32)
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def sample_candidates(video: Path, tmp: Path) -> tuple[list[Image.Image], float]:
    dur = duration_of(video)
    if dur < 2:
        raise VideoError("The video is too short. Record at least 5 seconds while turning the item.")
    if dur > 90:
        raise VideoError("The video is too long. 10 to 20 seconds is plenty.")
    fps = CANDIDATES / dur
    _run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"fps={fps:.4f},scale='min({MAX_SIDE},iw)':-2", "-q:v", "3", str(tmp / "f%03d.jpg")],
        180,
    )
    frames = [Image.open(p).convert("RGB") for p in sorted(tmp.glob("f*.jpg"))]
    if not frames:
        raise VideoError("No frames could be read from that video.")
    return frames, dur


@dataclass
class Views:
    """What an enrolment video leaves behind."""

    frames: list  # the whole frames used (saved, so the views can be made again with a better method later)
    crops: list  # the item cut out of each frame: what is fingerprinted
    vecs: np.ndarray  # fingerprints of the crops
    others: list  # things seen around the item that are not gear (furniture, bags): examples of what not to match
    report: FrameReport


def usable(frames: list[Image.Image], rep: FrameReport) -> list[Image.Image]:
    """Drop blurry and dark frames."""
    sharp = np.array([sharpness(f) for f in frames])
    bright = np.array([np.asarray(f.convert("L")).mean() for f in frames])
    keep = np.where((sharp >= max(8.0, np.percentile(sharp, 30))) & (bright > 35))[0]
    if len(keep) < 6:
        keep = np.argsort(-sharp)[: max(6, len(keep))]
        rep.warnings.append("Many frames were blurry or dark. Move slowly and use good light.")
    rep.sharp = int(len(keep))
    return [frames[i] for i in sorted(keep)]


def build_views(frames: list[Image.Image], embed, focus=None, max_frames: int = 20, rep: FrameReport | None = None) -> Views:
    """Find the item in each frame (`focus`, see providers/embedding.held_device), then keep a varied set of views of it
    (farthest-point sampling on the item's own fingerprints, so a new background never counts as a new view)."""
    rep = rep or FrameReport(candidates=len(frames), sharp=len(frames))
    if focus is not None:
        frames, crops, others = focus(frames)
        if len(crops) < 4:
            raise VideoError("The item couldn't be found in the video. Hold it in the middle so it fills about half the picture, in good light.")
    else:
        crops, others = frames, []
    vecs = embed(crops)
    sharp = np.array([sharpness(c) for c in crops])
    chosen = [int(np.argmax(sharp))]
    dist = 1 - vecs @ vecs[chosen[0]]
    while len(chosen) < min(max_frames, len(crops)):
        nxt = int(np.argmax(dist))
        if dist[nxt] < 0.02:  # everything left is a near-duplicate
            break
        chosen.append(nxt)
        dist = np.minimum(dist, 1 - vecs @ vecs[nxt])
    sel = vecs[chosen]
    rep.selected = len(chosen)
    spread = float(np.mean(1 - sel @ sel.T)) if len(chosen) > 1 else 0.0
    if rep.selected < 8 or spread < 0.06:
        rep.warnings.append("The views look too similar. Turn the item slowly so we see all sides, top and bottom, and the model label.")
    return Views([frames[i] for i in chosen], [crops[i] for i in chosen], sel, others, rep)


def process_video(video: Path, embed, focus=None, max_frames: int = 20) -> Views:
    with tempfile.TemporaryDirectory() as t:
        frames, dur = sample_candidates(video, Path(t))
    rep = FrameReport(duration=dur, candidates=len(frames))
    views = build_views(usable(frames, rep), embed, focus, max_frames, rep)
    if dur < 5:
        rep.warnings.append("Short video: 10 to 15 seconds gives better coverage.")
    return views


def process_uploaded_frames(frames: list[Image.Image], embed, focus=None, max_frames: int = 20) -> Views:
    """Frames the phone already picked (about 20 to 30 JPEGs, blurry and dark ones dropped). Only the rest is done here."""
    if len(frames) < 4:
        raise VideoError("Only a few usable frames arrived. Record the video again, turning the item slowly.")
    return build_views(frames, embed, focus, max_frames)
