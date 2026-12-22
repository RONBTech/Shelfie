/* Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE. */
// Light work done on the phone so the server (and the network) does less:
//   - imageQuality(): is this photo too dark or too blurry?
//   - extractFrames(): turn an enrolment video into ~20 sharp, varied JPEGs (instead of uploading the whole video)
// Only the video element, a canvas and plain arithmetic are used, so it runs on old phones too.
// If anything fails, callers fall back to uploading the original file.

export class Unsupported extends Error {} // this browser/phone can't do it: use the server fallback
export class BadVideo extends Error {} // the video itself is unusable: tell the person

const GRAY_W = 256;

function toGray(source, sw, sh) {
  const h = Math.max(1, Math.round((GRAY_W * sh) / sw));
  const c = document.createElement("canvas");
  c.width = GRAY_W;
  c.height = h;
  const ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(source, 0, 0, GRAY_W, h);
  const d = ctx.getImageData(0, 0, GRAY_W, h).data;
  const g = new Float32Array(GRAY_W * h);
  for (let i = 0, j = 0; i < d.length; i += 4, j++) g[j] = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
  return { g, w: GRAY_W, h };
}

// peak = brightness of the lit parts (0..255). edge = how strong the sharpest edges are (low = blurry).
export function measure(source, sw, sh) {
  const { g, w, h } = toGray(source, sw, sh);
  const sorted = Float32Array.from(g).sort();
  const peak = sorted[Math.floor(sorted.length * 0.95)] || 0; // brightness of the lit parts (a black background alone is not "dark")
  const laps = [];
  for (let y = 1; y < h - 1; y++) {
    for (let x = 1; x < w - 1; x++) {
      const i = y * w + x;
      laps.push(Math.abs(4 * g[i] - g[i - 1] - g[i + 1] - g[i - w] - g[i + w]));
    }
  }
  laps.sort((a, b) => a - b);
  return { peak, edge: laps[Math.floor(laps.length * 0.98)] || 0 };
}

export const DARK_BELOW = 60;
export const BLURRY_BELOW = 14;

// Returns "" if fine, otherwise a short instruction for the person.
export async function imageQuality(blob) {
  try {
    const bmp = await createImageBitmap(blob);
    const m = measure(bmp, bmp.width, bmp.height);
    bmp.close?.();
    if (m.peak < DARK_BELOW) return "This photo is very dark. Turn on a light or move to a brighter spot.";
    if (m.edge < BLURRY_BELOW) return "This photo looks blurry. Hold steady and move a little closer.";
  } catch {
    /* can't measure: don't block anyone */
  }
  return "";
}

function waitFor(el, ok, bad, ms) {
  return new Promise((resolve, reject) => {
    const done = (fn, v) => {
      clearTimeout(t);
      ok.forEach((e) => el.removeEventListener(e, onOk));
      bad.forEach((e) => el.removeEventListener(e, onBad));
      fn(v);
    };
    const onOk = () => done(resolve);
    const onBad = () => done(reject, new Unsupported("video error"));
    const t = setTimeout(() => done(reject, new Unsupported("timeout")), ms);
    ok.forEach((e) => el.addEventListener(e, onOk));
    bad.forEach((e) => el.addEventListener(e, onBad));
  });
}

// A phone that locks its screen pauses the page: video stops seeking until it is unlocked.
function whileHidden() {
  if (!document.hidden) return Promise.resolve(0);
  const from = performance.now();
  return new Promise((resolve) => {
    const back = () => {
      if (document.hidden) return;
      document.removeEventListener("visibilitychange", back);
      resolve(performance.now() - from);
    };
    document.addEventListener("visibilitychange", back);
  });
}

function thumbOf(source, sw, sh) {
  const c = document.createElement("canvas");
  c.width = c.height = 16;
  const ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(source, 0, 0, sw, sh, 0, 0, 16, 16);
  const d = ctx.getImageData(0, 0, 16, 16).data;
  const v = new Float32Array(16 * 16 * 3);
  let mean = 0;
  for (let i = 0, j = 0; i < d.length; i += 4) {
    v[j++] = d[i];
    v[j++] = d[i + 1];
    v[j++] = d[i + 2];
  }
  for (const x of v) mean += x;
  mean /= v.length;
  let norm = 0;
  for (let i = 0; i < v.length; i++) {
    v[i] -= mean;
    norm += v[i] * v[i];
  }
  norm = Math.sqrt(norm) || 1;
  for (let i = 0; i < v.length; i++) v[i] /= norm;
  return v;
}

const dist = (a, b) => {
  let dot = 0;
  for (let i = 0; i < a.length; i++) dot += a[i] * b[i];
  return 1 - dot;
};

// Pick up to `max` frames that are sharp enough and look different from each other.
export function pickFrames(frames, max = 20) {
  const warnings = [];
  const sorted = [...frames].map((f) => f.edge).sort((a, b) => a - b);
  const cut = Math.max(BLURRY_BELOW * 0.6, sorted[Math.floor(sorted.length * 0.3)] || 0);
  let pool = frames.filter((f) => f.edge >= cut && f.peak > DARK_BELOW * 0.9);
  if (pool.length < 6) {
    pool = [...frames].sort((a, b) => b.edge - a.edge).slice(0, Math.max(6, pool.length));
    warnings.push("Many frames were blurry or dark. Move slowly and use good light.");
  }
  const chosen = [pool.reduce((a, b) => (b.edge > a.edge ? b : a))];
  const nearest = pool.map((f) => dist(f.thumb, chosen[0].thumb));
  while (chosen.length < Math.min(max, pool.length)) {
    let bi = 0;
    for (let i = 1; i < pool.length; i++) if (nearest[i] > nearest[bi]) bi = i;
    if (nearest[bi] < 0.01) break; // everything left is a near-duplicate
    chosen.push(pool[bi]);
    for (let i = 0; i < pool.length; i++) nearest[i] = Math.min(nearest[i], dist(pool[i].thumb, pool[bi].thumb));
  }
  if (chosen.length < 8) warnings.push("The views look too similar. Turn the item slowly so we see all sides, top and bottom, and the model label.");
  return { chosen, warnings };
}

export async function extractFrames(file, { candidates = 30, max = 20, maxSide = 640, budgetMs = 40000, onProgress } = {}) {
  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  video.setAttribute("playsinline", "");
  let started = performance.now();
  try {
    video.src = url;
    for (let tries = 0; ; tries++) {
      try {
        await waitFor(video, ["loadeddata"], ["error"], 12000);
        break;
      } catch (err) {
        if (tries > 2 || !(document.hidden || err.message === "timeout")) throw err;
        started += await whileHidden(); // the screen went off while loading: try again once it is back
      }
    }
    const dur = video.duration;
    if (!video.videoWidth || !video.videoHeight || !Number.isFinite(dur)) throw new Unsupported("no video size");
    if (dur < 2) throw new BadVideo("The video is too short. Record at least 5 seconds while turning the item.");
    if (dur > 90) throw new BadVideo("The video is too long. 10 to 20 seconds is plenty.");

    const scale = Math.min(1, maxSide / Math.max(video.videoWidth, video.videoHeight));
    const w = Math.round(video.videoWidth * scale);
    const h = Math.round(video.videoHeight * scale);
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });

    const frames = [];
    let failures = 0;
    for (let i = 0; i < candidates; i++) {
      started += await whileHidden(); // time with the screen off doesn't count against the budget
      if (performance.now() - started > budgetMs) break;
      video.currentTime = Math.min(dur - 0.05, (dur * (i + 0.5)) / candidates);
      try {
        await waitFor(video, ["seeked"], ["error"], 4000);
      } catch {
        if (document.hidden) {
          // not the phone's fault: the screen went off mid-seek. Read this frame again once it is back.
          started += await whileHidden();
          i--;
          continue;
        }
        if (++failures > 3) throw new Unsupported("seeking is not working");
        continue;
      }
      ctx.drawImage(video, 0, 0, w, h);
      const m = measure(canvas, w, h);
      const blob = await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.85));
      if (!blob) throw new Unsupported("cannot encode");
      frames.push({ blob, thumb: thumbOf(canvas, w, h), ...m });
      onProgress?.((i + 1) / candidates);
    }
    if (frames.length < 8) throw new Unsupported("too few frames could be read");
    const { chosen, warnings } = pickFrames(frames, max);
    return { blobs: chosen.map((f) => f.blob), warnings, candidates: frames.length, seconds: dur };
  } finally {
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}
