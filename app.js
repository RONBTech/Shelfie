/* Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE. */
import { createClient } from "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.49.4/+esm";
import { BadVideo, extractFrames, imageQuality } from "./frames.js";
import {
  MAIN_ADMIN_EMAIL,
  RECOGNITION_API_URL,
  BRAND_NAME,
  BRAND_LOGO,
  ID_DOMAIN,
  STORAGE_BUCKET,
  SUPABASE_PUBLISHABLE_KEY,
  SUPABASE_URL,
} from "./config.js";

const supabase = createClient(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, {
  auth: {
    persistSession: true,
    autoRefreshToken: true,
    detectSessionInUrl: true,
  },
});

const ROLE_LABELS = {
  main_admin: "Main admin",
  admin: "Admin",
  manager: "Manager",
  staff: "Staff",
};

const state = {
  user: null,
  profile: null,
  role: "anon", // anon | staff | manager | admin | main_admin
  view: "catalog",
  adminTab: "equipment",
  search: "",
  category: "all",
  statusFilter: "all",
  historySearch: "",
  equipment: [],
  units: [],
  checkouts: [],
  roles: [],
  pendingAuthEmail: "",
  openDetailId: null,
  selected: new Set(), // unit ids ticked on All Gear
  bookings: [], // active, not-yet-finished bookings
  bookingsReady: true,
  approvals: { required: false, waiting: [], mine: [], requests: [], changes: [] }, // see "Admin approval"
};

let takeQueue = []; // unit ids in the open Take modal
let returnQueue = []; // unit ids in the open Return modal

// ---------- Helpers ----------
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function normalizeAdminId(raw) {
  const clean = String(raw || "").trim().toLowerCase();
  if (!clean) return "";
  return clean.includes("@") ? clean : `${clean}@${ID_DOMAIN}`;
}

function displayAdminId(email) {
  const clean = String(email || "");
  return clean.endsWith(`@${ID_DOMAIN}`) ? clean.slice(0, -`@${ID_DOMAIN}`.length) : clean;
}

function isManagerPlus() {
  return ["main_admin", "admin", "manager"].includes(state.role);
}

function isAdminPlus() {
  return ["main_admin", "admin"].includes(state.role);
}

function isMainAdmin() {
  return state.role === "main_admin";
}

function formatDateTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function timeAgo(iso) {
  if (!iso) return "";
  const diffMin = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 60000));
  if (diffMin < 1) return "just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return `${Math.floor(diffHr / 24)}d ago`;
}

// An icon from the sprite in index.html.
const icon = (name) => `<svg class="ico" aria-hidden="true"><use href="#i-${name}"/></svg>`;

function toast(message, type = "info") {
  const container = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function showInline(el, text) {
  if (!text) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.textContent = text;
  el.hidden = false;
}

// Client-side image compression (max 1400px JPEG) so phone camera shots upload fast
async function compressImageFile(file, maxDim = 1400, quality = 0.82) {
  if (!file) throw new Error("Please select a photo.");
  if (!file.type.startsWith("image/")) throw new Error("File must be an image.");

  const bitmap = await createImageBitmap(file);
  let { width, height } = bitmap;
  if (width > maxDim || height > maxDim) {
    const ratio = Math.min(maxDim / width, maxDim / height);
    width = Math.round(width * ratio);
    height = Math.round(height * ratio);
  }

  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(bitmap, 0, 0, width, height);
  bitmap.close();

  const blob = await new Promise((resolve) =>
    canvas.toBlob(resolve, "image/jpeg", quality)
  );
  if (!blob) throw new Error("Could not process image.");
  return blob;
}

// crypto.randomUUID only exists on HTTPS/localhost; a plain-HTTP LAN test link needs a fallback.
function randomId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}

async function uploadPhoto(file, folder) {
  const blob = await compressImageFile(file);
  const path = `${folder}/${randomId()}.jpg`;
  const { error } = await supabase.storage
    .from(STORAGE_BUCKET)
    .upload(path, blob, { contentType: "image/jpeg", upsert: false });
  if (error) throw new Error(`Photo upload failed: ${error.message}`);
  const { data } = supabase.storage.from(STORAGE_BUCKET).getPublicUrl(path);
  return data.publicUrl;
}

// Before anything is uploaded, ask the AI whether the condition photos show the gear being taken or returned.
// (The server checks again when the take or return is recorded, so this is only the quick, friendly version.)
async function checkPhotosShowGear(files, equipmentIds, verb) {
  const api = recognitionUrl();
  if (!api || !equipmentIds.length) return;
  if (files.includes(scan.seen.file) && equipmentIds.every((id) => scan.seen.ids.has(id))) return; // the scan just found them in this very photo
  let result;
  try {
    const fd = new FormData();
    for (const f of files) fd.append("images", await compressImageFile(f, 1000), "photo.jpg");
    fd.append("equipment_ids", equipmentIds.join(","));
    const res = await fetch(`${api}/verify`, { method: "POST", body: fd });
    if (!res.ok) return; // AI busy or off: the server decides when the take is recorded
    result = await res.json();
  } catch {
    return;
  }
  if (!result.ok) {
    const what = result.missing?.length ? result.missing.join(" and ") : "the gear";
    throw new Error(`We can't see ${what} in your photo. Take a photo of the gear you are ${verb}, with it clearly in view.`);
  }
}

// co / ret take several photos (stored in the one DB text column, one URL per line);
// eq (gear catalogue photo) stays a single photo.
const MAX_PHOTOS = { co: 8, ret: 8, eq: 1, scan: 1 }; // scan: the photo goes straight to the scanner
const photoState = {};
for (const k of Object.keys(MAX_PHOTOS)) {
  photoState[k] = {
    files: [],
    stream: null,
    facingMode: "environment",
    get file() {
      return this.files[0] || null;
    },
  };
}

// A photo column may hold several URLs separated by whitespace/newlines.
function photoList(value) {
  return String(value || "")
    .split(/\s+/)
    .filter(Boolean);
}
function firstPhoto(value) {
  return photoList(value)[0] || "";
}
// The small copy of a stored photo, for lists. Servers that don't make small copies ignore the ?w and send the full one.
function smallPhoto(url) {
  return /\/storage\/v1\/object\/public\/[^?]+$/.test(url || "") ? `${url}?w=640` : url || "";
}
// What the person wrote about the condition, shown as their words (old records hold Good/Fair/…)
function saidHtml(label, text) {
  return text ? `<p class="said"><span>${label}</span> “${esc(text)}”</p>` : "";
}
function photoBadge(value) {
  const n = photoList(value).length;
  return n > 1 ? `<span class="photo-count-badge">+${n - 1}</span>` : "";
}

function stopCamera(key) {
  const entry = photoState[key];
  if (!entry) return;
  if (entry.stream) {
    entry.stream.getTracks().forEach((t) => t.stop());
    entry.stream = null;
  }
  const video = $(`#${key}-cam-video`);
  const stage = $(`#${key}-cam-stage`);
  if (video) video.srcObject = null;
  if (stage) stage.hidden = true;
}

// Only the closing window's own camera: the scan popup closes just as the scan window's camera starts.
function stopCamerasIn(dlg) {
  Object.keys(photoState)
    .filter((key) => dlg.contains($(`#${key}-cam-stage`)))
    .forEach(stopCamera);
}

let photoObjectUrls = {};

function renderPhotoWidget(key) {
  const entry = photoState[key];
  const grid = $(`#${key}-photo-grid`);
  const controls = $(`[data-photo-widget="${key}"] > .photo-upload-controls`);
  (photoObjectUrls[key] || []).forEach((u) => URL.revokeObjectURL(u));
  photoObjectUrls[key] = entry.files.map((f) => URL.createObjectURL(f));
  grid.innerHTML = entry.files
    .map(
      (_, i) => `
      <div class="photo-preview-wrap">
        <img class="photo-preview" src="${photoObjectUrls[key][i]}" alt="Photo ${i + 1}">
        <button class="photo-remove" type="button" data-photo-remove="${key}" data-photo-index="${i}" aria-label="Remove photo ${i + 1}">&minus;</button>
      </div>`
    )
    .join("");
  grid.hidden = entry.files.length === 0;
  const full = entry.files.length >= MAX_PHOTOS[key];
  if (controls) {
    controls.hidden = full;
    const label = controls.querySelector("[data-cam-open] span");
    if (label) label.textContent = entry.files.length && MAX_PHOTOS[key] > 1 ? "Add another" : "Take photo";
  }
}

// file = null clears everything; otherwise add (or replace, for single-photo widgets)
function setSelectedPhoto(key, file) {
  const entry = photoState[key];
  if (!file) {
    entry.files = [];
  } else if (MAX_PHOTOS[key] === 1) {
    entry.files = [file];
  } else if (entry.files.length < MAX_PHOTOS[key]) {
    entry.files.push(file);
  }
  renderPhotoWidget(key);
}

function removePhoto(key, index) {
  photoState[key].files.splice(index, 1);
  renderPhotoWidget(key);
}

function resetPhotoWidget(key) {
  stopCamera(key);
  setSelectedPhoto(key, null);
  const f1 = $(`#${key}-photo`);
  const f2 = $(`#${key}-photo-capture`);
  if (f1) f1.value = "";
  if (f2) f2.value = "";
}

const isLaptop = () => window.matchMedia("(hover: hover) and (pointer: fine)").matches;

async function openCamera(key) {
  stopCamera(key);
  const entry = photoState[key];
  // Embedded view on laptops only; phones and tablets use their own full-screen camera.
  if (!isLaptop() || !navigator.mediaDevices?.getUserMedia) {
    $(`#${key}-photo-capture`)?.click();
    return;
  }
  try {
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: entry.facingMode } },
        audio: false,
      });
    } catch {
      stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    }
    const video = $(`#${key}-cam-video`);
    const stage = $(`#${key}-cam-stage`);
    if (stage.closest("dialog")?.open === false) {
      stream.getTracks().forEach((t) => t.stop()); // closed while the camera was starting: don't leave it on
      return;
    }
    entry.stream = stream;
    video.srcObject = stream;
    stage.hidden = false;
    await video.play();
  } catch (err) {
    if ($(`#${key}-cam-stage`)?.closest("dialog")?.open === false) return;
    toast("Camera unavailable — opening photo picker instead.", "info");
    $(`#${key}-photo-capture`)?.click();
  }
}

async function snapCameraPhoto(key) {
  const video = $(`#${key}-cam-video`);
  if (!video || !video.videoWidth) return;
  const canvas = document.createElement("canvas");
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  canvas.getContext("2d").drawImage(video, 0, 0);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
  if (!blob) {
    toast("Could not capture frame.", "error");
    return;
  }
  const file = new File([blob], `camera-${Date.now()}.jpg`, { type: "image/jpeg" });
  stopCamera(key);
  if (key === "scan") runScan(file);
  else setSelectedPhoto(key, file);
}

function bindPhotoWidget(key) {
  for (const id of [`#${key}-photo`, `#${key}-photo-capture`]) {
    const input = $(id);
    if (!input) continue;
    input.addEventListener("change", () => {
      const file = input.files?.[0];
      if (file) {
        stopCamera(key);
        setSelectedPhoto(key, file);
      }
      input.value = "";
    });
  }
}

function openLightbox(src, caption = "") {
  const photos = photoList(src);
  $("#lightbox-gallery").innerHTML = photos
    .map((u, i) => `<img src="${esc(u)}" alt="Photo ${i + 1} of ${photos.length}">`)
    .join("");
  $("#lightbox-caption").textContent = photos.length > 1 ? `${caption} · ${photos.length} photos` : caption;
  $("#modal-lightbox").showModal();
}

// ---------- Data Loading ----------
async function loadSessionAndProfile() {
  const {
    data: { session },
  } = await supabase.auth.getSession();

  state.user = session?.user ?? null;

  if (!state.user) {
    state.role = "anon";
    state.profile = null;
    state.roles = [];
    return;
  }

  const email = (state.user.email || "").toLowerCase().trim();
  const [roleRes, profRes] = await Promise.all([
    supabase.rpc("get_my_role"),
    supabase.from("profiles").select("*").eq("id", state.user.id).maybeSingle(),
  ]);

  if (!roleRes.error && roleRes.data) {
    state.role = roleRes.data;
  } else {
    state.role = email === MAIN_ADMIN_EMAIL ? "main_admin" : "staff";
  }

  state.profile = profRes.data || { email, full_name: "", phone: "" };
}

function loadSavedStaff() {
  try {
    return JSON.parse(localStorage.getItem("shelfie_staff_info") || "null") || {};
  } catch {
    return {};
  }
}

function saveStaffInfo(info) {
  try {
    localStorage.setItem("shelfie_staff_info", JSON.stringify(info));
  } catch {}
}

// ---------- Face ID, fingerprint or screen lock identity (WebAuthn passkey, this device only) ----------
// The person types their name once, the phone creates a passkey, and from then on
// Face ID, fingerprint or screen lock is what unlocks that name. The name lives on the device.
const PASSKEY_KEY = "shelfie_passkey";
const NAME_INPUT = { co: "#co-name", ret: "#ret-by", bk: "#bk-name" };
const identity = { co: false, ret: false, bk: false }; // true while a remembered identity replaces the name field
const verified = { co: "", ret: "", bk: "" }; // name confirmed with Face ID, fingerprint or screen lock in the open form

const toB64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
const fromB64 = (str) => Uint8Array.from(atob(str), (c) => c.charCodeAt(0));
const randomBytes = (n) => crypto.getRandomValues(new Uint8Array(n));

function loadPasskey() {
  try {
    const pk = JSON.parse(localStorage.getItem(PASSKEY_KEY) || "null");
    return pk?.id && pk?.name ? pk : null;
  } catch {
    return null;
  }
}

function forgetPasskey() {
  try {
    localStorage.removeItem(PASSKEY_KEY);
  } catch {}
}

let biometricsSupport = null;
async function biometricsAvailable() {
  if (biometricsSupport === null) {
    try {
      biometricsSupport =
        !!window.PublicKeyCredential &&
        window.isSecureContext &&
        (await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable());
    } catch {
      biometricsSupport = false;
    }
  }
  return biometricsSupport;
}

async function enrollPasskey(name) {
  const cred = await navigator.credentials.create({
    publicKey: {
      challenge: randomBytes(32),
      rp: { name: BRAND_NAME, id: location.hostname },
      user: { id: randomBytes(16), name, displayName: name },
      pubKeyCredParams: [
        { type: "public-key", alg: -7 },
        { type: "public-key", alg: -257 },
      ],
      authenticatorSelection: {
        authenticatorAttachment: "platform",
        userVerification: "required",
        residentKey: "discouraged", // device-bound: we only need "is this the same phone owner"
      },
      timeout: 60000,
    },
  });
  localStorage.setItem(PASSKEY_KEY, JSON.stringify({ id: toB64(cred.rawId), name }));
}

async function verifyPasskey() {
  const pk = loadPasskey();
  if (!pk) throw new Error("No saved identity on this phone.");
  await navigator.credentials.get({
    publicKey: {
      challenge: randomBytes(32),
      rpId: location.hostname,
      allowCredentials: [{ type: "public-key", id: fromB64(pk.id), transports: ["internal"] }],
      userVerification: "required",
      timeout: 60000,
    },
  });
  return pk.name;
}

// ---------- Return reminders (push notifications, no accounts or emails) ----------
// ---- push notifications: signed up automatically when gear is taken, so the phone reminds them
// even with the website closed. Browsers only allow this on https, and iPhones only from the Home Screen.
const pushSupported = () =>
  window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
const isIos = () => /iPhone|iPad|iPod/i.test(navigator.userAgent);

// Must run straight from the person's tap (that is when browsers allow the permission question).
// Returns "granted", or why not: "denied" | "ios" | "unsupported" | "failed".
async function ensurePushPermission() {
  if (!pushSupported()) return isIos() && window.isSecureContext && !navigator.standalone ? "ios" : "unsupported";
  try {
    const perm = Notification.permission === "default" ? await Notification.requestPermission() : Notification.permission;
    return perm === "granted" ? "granted" : "denied";
  } catch {
    return "failed";
  }
}

const keyBytes = (b64) => Uint8Array.from(atob(b64.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(b64.length / 4) * 4, "=")), (c) => c.charCodeAt(0));

async function pushSubscription() {
  const reg = await navigator.serviceWorker.register("/sw.js");
  await navigator.serviceWorker.ready;
  const { key } = await (await fetch("/push/key")).json();
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
  return sub.toJSON();
}

// Tell the server which gear this phone should be reminded about.
async function linkPushReminders(checkoutIds, request = null) {
  try {
    const subscription = await pushSubscription();
    const res = await fetch("/push/subscribe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subscription, checkout_ids: checkoutIds, request_id: request?.id, request_token: request?.token }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

const WHY_NO_PUSH = {
  denied: "Notifications are blocked for this site, so we can't remind you. Allow them in your browser's site settings next time.",
  ios: "To get reminders as notifications, add Shelfie to your Home Screen (Share, then Add to Home Screen) and take gear from there.",
  unsupported: "This browser can't send notifications here.",
  failed: "Notifications could not be switched on.",
};

// Reminders could not be switched on for this phone: say why, so the person knows to watch the time.
function showNoReminderNotice(dueIso, names, why) {
  const label = `${names[0]}${names.length > 1 ? ` +${names.length - 1} more` : ""}`;
  $("#rem-title").textContent = names.length > 1 ? `${names.length} items taken` : "Gear taken";
  $("#rem-text").textContent = `${label} is due back by ${formatDateTime(dueIso)}. ${WHY_NO_PUSH[why] || ""} Please remember to return it on time.`;
  $("#modal-reminder").showModal();
}

const isOverdue = (c) => !!c.expected_return_at && !c.returned_at && new Date(c.expected_return_at).getTime() < Date.now();

function overdueText(c) {
  const mins = Math.max(1, Math.round((Date.now() - new Date(c.expected_return_at).getTime()) / 60000));
  if (mins < 90) return `${mins} min late`;
  const h = Math.round(mins / 60);
  return h < 48 ? `${h} h late` : `${Math.round(h / 24)} days late`;
}

function dueText(c) {
  if (!c.expected_return_at) return "Taken";
  const h = Math.round((new Date(c.expected_return_at).getTime() - Date.now()) / 3600000);
  if (h < 1) return "Due soon";
  return h < 48 ? `Due in ${h} h` : `Due in ${Math.round(h / 24)} days`;
}

// Managers can get a push on their own phone whenever gear becomes late.
const LATE_ALERT_KEY = "shelfie_late_alerts";
function renderLateAlertButton() {
  const btn = $("#btn-alert-late");
  if (!btn) return;
  btn.hidden = !isManagerPlus() || !pushSupported();
  btn.innerHTML = `${icon("bell")}Alerts ${localStorage.getItem(LATE_ALERT_KEY) === "1" ? "on" : "off"}`;
}

async function toggleLateAlerts() {
  const turnOn = localStorage.getItem(LATE_ALERT_KEY) !== "1";
  try {
    if (turnOn) {
      const perm = await ensurePushPermission();
      if (perm !== "granted") return toast(WHY_NO_PUSH[perm] || "Notifications could not be switched on.", "error");
    }
    const subscription = await pushSubscription();
    const res = await fetch("/push/manager", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(await authHeader()) },
      body: JSON.stringify({ subscription, on: turnOn }),
    });
    if (!res.ok) throw new Error("The server said no.");
    localStorage.setItem(LATE_ALERT_KEY, turnOn ? "1" : "0");
    toast(turnOn ? `This phone will be alerted ${isAdminPlus() ? "about new requests and late gear" : "when gear is late"}.` : "Alerts are off on this phone.", "success");
  } catch (err) {
    toast(err.message || "Could not change alerts.", "error");
  }
  renderLateAlertButton();
}

// ---------- Who is using this page (asked when it opens) ----------
// First visit: type your name, optionally "remember me" (Face ID, fingerprint or screen lock where available).
// Later visits: the page asks for Face ID, fingerprint or screen lock straight away. This only identifies
// the borrower on this device; the server records whatever name it is sent.
// Devices without Face ID, fingerprint or screen lock are never remembered: the name is typed on every visit.
const me = { name: "", checked: false }; // checked = confirmed by Face ID, fingerprint or screen lock

function setMe(name, checked) {
  me.name = name;
  me.checked = checked;
  renderWhoami();
}

function forgetMe() {
  forgetPasskey();
  try {
    localStorage.removeItem("shelfie_staff_info");
  } catch {}
  setMe("", false);
}

function renderWhoami() {
  const chip = $("#whoami");
  chip.hidden = !!state.profile?.full_name; // signed-in staff already show in the header
  chip.classList.toggle("is-known", !!me.name);
  chip.innerHTML = `
    <span class="whoami-avatar" aria-hidden="true">${me.name ? esc(me.name.trim().charAt(0).toUpperCase()) : icon("user")}</span>
    <span class="whoami-name">${me.name ? esc(me.name) : "Who are you?"}</span>`;
}

// Fill the dialog for the current situation: unknown, remembered (needs a check), or identified.
async function renderIdentityDialog() {
  const bio = await biometricsAvailable();
  const pk = bio ? loadPasskey() : null;
  const known = me.name || pk?.name || "";
  showInline($("#who-error"), "");
  $("#who-new").hidden = !!known;
  $("#who-known").hidden = !known;
  $("#who-name").required = !known;
  $("#who-remember").closest("label").hidden = !bio;
  if (known) {
    $("#who-known-name").textContent = known;
    $("#who-avatar").textContent = known.trim().charAt(0).toUpperCase();
    $("#who-status").textContent = me.name ? (me.checked ? "Identified" : "Using this name") : "Remembered on this device";
  }
  $("#who-submit").textContent = me.name ? "Done" : known ? "Identify yourself" : "Continue";
}

async function confirmRemembered() {
  setMe(await verifyPasskey(), true);
  $("#modal-identity").close();
  toast(`Hi ${me.name}.`, "success");
}

async function submitIdentity(e) {
  e.preventDefault();
  if (me.name) return $("#modal-identity").close();
  const bio = await biometricsAvailable();
  if (bio && loadPasskey()) {
    try {
      await confirmRemembered();
    } catch (err) {
      showInline($("#who-error"), identityError(err));
    }
    return;
  }
  const name = $("#who-name").value.trim();
  if (name.length < 2) return showInline($("#who-error"), "Please enter your full name.");
  let checked = false;
  if (bio && $("#who-remember").checked) {
    try {
      await enrollPasskey(name);
      checked = true;
    } catch {
      toast("Face ID, fingerprint or screen lock was not set up, so you'll be asked again next time.", "info");
    }
  }
  setMe(name, checked);
  $("#modal-identity").close();
}

async function openIdentityDialog() {
  await renderIdentityDialog();
  $("#modal-identity").showModal();
}

// Runs once when the page opens.
async function startIdentity() {
  renderWhoami();
  if (state.profile?.full_name) return;
  const bio = await biometricsAvailable();
  await openIdentityDialog();
  if (bio && loadPasskey()) {
    // Ask straight away. Some browsers only allow this after a tap; then the button does it.
    confirmRemembered().catch(() => {});
  }
}

function initIdentity() {
  $("#whoami").addEventListener("click", openIdentityDialog);
  $("#form-identity").addEventListener("submit", submitIdentity);
  $("#who-switch").addEventListener("click", () => {
    forgetMe();
    renderIdentityDialog();
  });
}

// Decide which UI to show in a Take / Return modal: verified identity, or name field.
async function prepareIdentity(key, fallbackName) {
  const input = $(NAME_INPUT[key]);
  const field = $(`#${key}-name-field`);
  const card = $(`#${key}-identity`);
  const bioOpt = $(`#${key}-bio-opt`);
  const pk = state.profile?.full_name ? null : loadPasskey();

  identity[key] = false;
  verified[key] = "";
  card.hidden = true;
  field.hidden = false;
  input.required = true;
  bioOpt.hidden = true;
  // never pre-fill a name on a device that can't check who is holding it
  input.value = state.profile?.full_name || ((await biometricsAvailable()) && fallbackName) || "";

  if (state.profile?.full_name) return; // signed-in staff already have a name
  if (me.name) {
    // already identified when the page opened
    identity[key] = true;
    verified[key] = me.name;
    $(`#${key}-identity-name`).textContent = me.name;
    $(`#${key}-identity-avatar`).textContent = me.name.trim().charAt(0).toUpperCase();
    showVerified(key, true);
    if (!me.checked) $(`#${key}-identity-status`).textContent = "Using this name";
    card.hidden = false;
    field.hidden = true;
    input.required = false;
    return;
  }
  if (pk && (await biometricsAvailable())) {
    identity[key] = true;
    $(`#${key}-identity-name`).textContent = pk.name;
    $(`#${key}-identity-avatar`).textContent = pk.name.trim().charAt(0).toUpperCase();
    showVerified(key, false);
    card.hidden = false;
    field.hidden = true;
    input.required = false;
    return;
  }
  bioOpt.hidden = !(await biometricsAvailable());
}

function showVerified(key, done) {
  $(`#${key}-identity-status`).textContent = done ? "Identified" : "Remembered on this device";
  $(`[data-identify="${key}"]`).hidden = done;
}

function identityError(err) {
  return err?.name === "NotAllowedError"
    ? "Face ID, fingerprint or screen lock was cancelled. Try again, or choose “Not you?” to type a name."
    : "Couldn't verify with Face ID, fingerprint or screen lock. Choose “Not you?” to type a name instead.";
}

async function identify(key) {
  try {
    verified[key] = await verifyPasskey();
    setMe(verified[key], true);
    showVerified(key, true);
  } catch (err) {
    toast(identityError(err), "error");
  }
}

function switchIdentity(key) {
  forgetMe();
  identity[key] = false;
  verified[key] = "";
  $(`#${key}-identity`).hidden = true;
  $(`#${key}-name-field`).hidden = false;
  $(NAME_INPUT[key]).required = true;
  $(NAME_INPUT[key]).value = "";
  $(`#${key}-bio-opt`).hidden = !biometricsSupport;
  $(NAME_INPUT[key]).focus();
}

// Returns the person's name, prompting Face ID, fingerprint or screen lock when an identity is saved.
async function resolveName(key) {
  if (identity[key]) {
    if (verified[key]) return verified[key]; // already identified with the button: don't ask twice
    try {
      return await verifyPasskey();
    } catch (err) {
      throw new Error(identityError(err));
    }
  }
  const name = $(NAME_INPUT[key]).value.trim();
  if (!name) throw new Error("Please enter your name.");
  if (!$(`#${key}-bio-opt`).hidden && $(`#${key}-bio-remember`).checked) {
    try {
      await enrollPasskey(name);
      toast("Saved. Next time just tap “Identify yourself”.", "success");
    } catch {
      // Cancelled or unsupported: continue with the typed name.
    }
  }
  return name;
}

async function loadInventoryData() {
  const queries = [
    supabase.from("equipment").select("*").order("name", { ascending: true }),
    supabase
      .from("equipment_units")
      .select("*")
      .order("unit_label", { ascending: true }),
    supabase
      .from("checkouts")
      .select("*")
      .order("checked_out_at", { ascending: false })
      .limit(400),
  ];

  queries.push(
    supabase
      .from("bookings")
      .select("id,borrower_name,purpose,start_at,end_at,status,booking_units(unit_id)")
      .eq("status", "active")
      .gt("end_at", new Date().toISOString())
      .order("start_at", { ascending: true })
  );

  if (isMainAdmin()) {
    queries.push(
      supabase
        .from("role_assignments")
        .select("*")
        .order("created_at", { ascending: true })
    );
  }

  const [results] = await Promise.all([Promise.all(queries), loadApprovals()]);

  if (results[0].error) throw results[0].error;
  if (results[1].error) throw results[1].error;

  state.equipment = results[0].data || [];
  state.units = results[1].data || [];
  state.checkouts = results[2] && !results[2].error ? results[2].data || [] : [];
  // results[3] = bookings (table may not exist until supabase/bookings.sql has been run)
  state.bookingsReady = !results[3].error;
  state.bookings = state.bookingsReady ? results[3].data || [] : [];
  state.roles =
    isMainAdmin() && results[4] && !results[4].error ? results[4].data || [] : [];
  const liveUnitIds = new Set(state.units.map((u) => u.id));
  state.selected = new Set([...state.selected].filter((id) => liveUnitIds.has(id)));
}

function getUnitsByEquipment(equipmentId) {
  return state.units.filter((u) => u.equipment_id === equipmentId);
}

function getCheckoutById(checkoutId) {
  return state.checkouts.find((c) => c.id === checkoutId) || null;
}

function getEquipmentById(equipmentId) {
  return state.equipment.find((e) => e.id === equipmentId) || null;
}

function getUnitById(unitId) {
  return state.units.find((u) => u.id === unitId) || null;
}

// ---------- Bookings helpers ----------
const BOOKING_TOKENS_KEY = "shelfie_booking_tokens";

function loadBookingTokens() {
  try {
    return JSON.parse(localStorage.getItem(BOOKING_TOKENS_KEY) || "{}") || {};
  } catch {
    return {};
  }
}

function saveBookingToken(id, token) {
  try {
    localStorage.setItem(BOOKING_TOKENS_KEY, JSON.stringify({ ...loadBookingTokens(), [id]: token }));
  } catch {}
}

function getBookingsForUnit(unitId) {
  return state.bookings.filter((b) => (b.booking_units || []).some((bu) => bu.unit_id === unitId));
}

function unitLabel(unitId) {
  const u = getUnitById(unitId);
  const eq = u ? getEquipmentById(u.equipment_id) : null;
  if (!u || !eq) return "Item";
  return getUnitsByEquipment(eq.id).length > 1 ? `${eq.name} ${u.unit_label}` : eq.name;
}

function formatRange(startIso, endIso) {
  return `${formatDateTime(startIso)} → ${formatDateTime(endIso)}`;
}

// Why this unit can't be taken right now because of someone else's booking ("" = fine).
function takeConflict(unitId, expectedIso) {
  const now = Date.now();
  const exp = expectedIso ? new Date(expectedIso).getTime() : null;
  const mine = loadBookingTokens();
  for (const b of getBookingsForUnit(unitId)) {
    if (mine[b.id]) continue;
    const start = new Date(b.start_at).getTime();
    const end = new Date(b.end_at).getTime();
    if (end <= now) continue;
    if (start <= now) {
      return `${unitLabel(unitId)} is booked by ${b.borrower_name} until ${formatDateTime(b.end_at)}.`;
    }
    if (exp === null || exp > start) {
      return `${unitLabel(unitId)} is booked by ${b.borrower_name} from ${formatDateTime(b.start_at)}. Set an Expected Return before then.`;
    }
  }
  return "";
}

// ---------- Admin approval for taking gear ----------
// One switch for all gear (Admin > Requests). While it is on, the Take form sends a request, and the gear is
// recorded as taken only once an admin approves it. The server enforces this; the page only shows it.
const REQUEST_TOKENS_KEY = "shelfie_take_requests"; // this phone's own requests: {id: token}

function loadRequestTokens() {
  try {
    return JSON.parse(localStorage.getItem(REQUEST_TOKENS_KEY) || "{}") || {};
  } catch {
    return {};
  }
}

function saveRequestTokens(tokens) {
  try {
    localStorage.setItem(REQUEST_TOKENS_KEY, JSON.stringify(tokens));
  } catch {}
}

function forgetRequest(id) {
  const tokens = loadRequestTokens();
  delete tokens[id];
  saveRequestTokens(tokens);
  state.approvals.mine = state.approvals.mine.filter((r) => r.id !== id);
}

async function loadApprovals() {
  const { data, error } = await supabase.rpc("take_approvals", { p_mine: loadRequestTokens() });
  if (!error && data) state.approvals = data; // on a network hiccup keep what we knew
}

const mustAsk = () => state.approvals.required && !isAdminPlus();
const waitingRequest = (unitId) => state.approvals.waiting.find((r) => r.unit_ids.includes(unitId)) || null;
const canTakeNow = (unit) => unit?.status === "available" && !waitingRequest(unit.id);
const takeWord = () => (mustAsk() ? "Request" : "Take");

function renderMyRequests() {
  const wrap = $("#my-requests");
  const tokens = loadRequestTokens();
  const mine = state.approvals.mine.filter((r) => tokens[r.id]);
  wrap.hidden = mine.length === 0;
  wrap.innerHTML = mine
    .map((r) => {
      const items = esc(r.items.join(", "));
      const text = {
        pending: [`Waiting for an admin`, `${items} · asked ${esc(timeAgo(r.requested_at))}. Please don't take it yet.`],
        approved: [`Approved: you can take it`, `${items}. Bring it back by ${esc(formatDateTime(r.expected_return_at))}.`],
        declined: [`Declined`, `${items}.${r.decision_note ? ` ${esc(r.decision_note.replace(/([^.!?])$/, "$1."))}` : ""} Please leave it in place.`],
        cancelled: [`Cancelled`, `${items}.`],
      }[r.status];
      return `
        <div class="my-request ${esc(r.status)}">
          <div><strong>${text[0]}</strong><span>${text[1]}</span></div>
          ${
            r.status === "pending"
              ? `<button class="button ghost sm" type="button" data-cancel-request="${esc(r.id)}">Cancel</button>`
              : `<button class="button secondary sm" type="button" data-dismiss-request="${esc(r.id)}">OK</button>`
          }
        </div>`;
    })
    .join("");
}

const REQUEST_BADGE = { pending: "partial", approved: "available", declined: "overdue", cancelled: "maintenance" };

function renderRequestsTab() {
  if (!isManagerPlus()) return;
  const { required, requests, changes } = state.approvals;
  const waiting = requests.filter((r) => r.status === "pending");
  $("#count-requests").textContent = waiting.length || "";
  $("#count-admin").textContent = waiting.length || "";

  const who = (email) => esc(displayAdminId(email || "") || "unknown");
  const option = (on, label) =>
    `<button type="button" class="${required === on ? "active" : ""}" data-set-approval="${on ? "on" : "off"}" aria-pressed="${required === on}" ${isAdminPlus() ? "" : "disabled"}>${label}</button>`;
  const last = changes[0];

  const cards = waiting
    .map((r) => {
      const conflict = r.unit_ids.map((id) => takeConflict(id, r.expected_return_at)).find(Boolean);
      return `
        <div class="loan-card">
          <div class="photo-pair">
            ${photoList(r.checkout_photo_url).map((src) => photoThumb(src, "Condition", `Asked by ${r.borrower_name}`)).join("")}
          </div>
          <div class="loan-main">
            <h3>${esc(r.items.join(", "))}</h3>
            <p class="loan-who">${esc(r.borrower_name)}${r.purpose ? ` <span>· ${esc(r.purpose)}</span>` : ""}</p>
            <div class="loan-meta">
              <span>Asked ${esc(timeAgo(r.requested_at))}</span>
              <span>Due ${esc(formatDateTime(r.expected_return_at))}</span>
            </div>
            ${saidHtml("Condition:", r.checkout_condition)}
            ${r.checkout_notes ? `<p class="request-note">Notes: ${esc(r.checkout_notes)}</p>` : ""}
            ${conflict ? `<p class="request-note scan-warn">${esc(conflict)}</p>` : ""}
          </div>
          ${
            isAdminPlus()
              ? `<div class="loan-actions request-actions">
                  <button class="button primary sm" type="button" data-decide-request="${esc(r.id)}" data-approve="1">Approve</button>
                  <button class="button danger sm" type="button" data-decide-request="${esc(r.id)}">Decline</button>
                </div>`
              : `<span class="field-hint">An admin has to answer this.</span>`
          }
        </div>`;
    })
    .join("");

  const log = [
    ...requests.filter((r) => r.status !== "pending").map((r) => ({ at: r.decided_at, r })),
    ...changes.map((c) => ({ at: c.changed_at, c })),
  ].sort((a, b) => String(b.at).localeCompare(String(a.at)));
  const logRows = log
    .map(({ r, c }) =>
      c
        ? `<tr><td>Approval turned ${c.required ? "on" : "off"}</td><td>—</td><td>—</td><td>${who(c.changed_by)}<div class="field-hint">${esc(formatDateTime(c.changed_at))}</div></td></tr>`
        : `<tr>
            <td><strong>${esc(r.items.join(", "))}</strong>${r.purpose ? `<div class="field-hint">${esc(r.purpose)}</div>` : ""}</td>
            <td>${esc(r.borrower_name)}<div class="field-hint">${esc(formatDateTime(r.requested_at))}</div></td>
            <td><span class="status-badge ${REQUEST_BADGE[r.status]}">${esc(r.status[0].toUpperCase() + r.status.slice(1))}</span></td>
            <td>${r.status === "cancelled" ? "The borrower" : who(r.decided_by)}<div class="field-hint">${esc(formatDateTime(r.decided_at))}${r.decision_note ? ` · ${esc(r.decision_note)}` : ""}</div></td>
          </tr>`
    )
    .join("");

  $("#admin-tab-requests").innerHTML = `
    <div class="panel approval-switch">
      <div>
        <h3>Admin approval before gear is taken</h3>
        <p class="field-hint">${
          required
            ? "On: people send a request, and gear counts as taken only after an admin approves it. Applies to all gear."
            : "Off: anyone can take gear straight away. Applies to all gear."
        }${last ? ` Turned ${last.required ? "on" : "off"} by ${who(last.changed_by)}, ${esc(formatDateTime(last.changed_at))}.` : ""}</p>
      </div>
      <div class="segmented" role="group" aria-label="Admin approval">${option(true, "On")}${option(false, "Off")}</div>
    </div>
    <h3 class="request-head">Waiting for an answer</h3>
    <div class="loan-list">${cards || `<div class="empty-state is-small"><p>No requests are waiting.</p></div>`}</div>
    <h3 class="request-head">Log</h3>
    ${
      logRows
        ? `<div class="panel table-wrap"><table><thead><tr><th>Gear</th><th>Requested by</th><th>Result</th><th>Answered by</th></tr></thead><tbody>${logRows}</tbody></table></div>`
        : `<div class="empty-state is-small"><p>Answered requests will be listed here.</p></div>`
    }`;
}

// Admins see new requests, and borrowers their answer, without reloading.
async function pollApprovals() {
  if (document.hidden || !(isManagerPlus() || state.approvals.required || state.approvals.mine.some((r) => r.status === "pending"))) return;
  const before = JSON.stringify(state.approvals);
  await loadApprovals();
  if (JSON.stringify(state.approvals) === before) return;
  await loadInventoryData().catch(() => {});
  renderHeaderAndStats();
  renderMyRequests();
  renderCatalog();
  renderSelectBar();
  renderCheckedOutView();
  renderHistoryView();
  renderRequestsTab(); // not the whole admin view: someone may be typing in it
}

async function handleSetApproval(on) {
  const { error } = await supabase.rpc("set_take_approval", { p_required: on });
  if (error) toast(error.message, "error");
  else toast(on ? "On: gear can be taken only after an admin approves." : "Off: gear can be taken straight away.", "success");
  await refreshAll();
}

async function handleDecideRequest(btn) {
  const approve = btn.dataset.approve === "1";
  let note = "";
  if (!approve) {
    note = prompt("Why? The borrower will see this. (You can leave it empty.)", "");
    if (note === null) return;
  }
  btn.disabled = true;
  const { error } = await supabase.rpc("decide_take_request", { p_request_id: btn.dataset.decideRequest, p_approve: approve, p_note: note });
  if (error) toast(error.message, "error");
  else toast(approve ? "Approved. The gear is now recorded as taken." : "Declined.", "success");
  await refreshAll();
}

async function handleCancelRequest(id) {
  if (!confirm("Cancel this request?")) return;
  const { error } = await supabase.rpc("cancel_take_request", { p_request_id: id, p_token: loadRequestTokens()[id] || "" });
  if (error) toast(error.message, "error");
  else {
    forgetRequest(id);
    toast("Request cancelled.");
  }
  await refreshAll();
}

// Links from notifications: /#requests opens the admin's list, /#taken the gear that is out.
function openFromHash() {
  if (location.hash === "#requests" && isManagerPlus()) {
    switchView("admin");
    switchAdminTab("requests");
  } else if (location.hash === "#taken") switchView("checked-out");
  else return;
  history.replaceState(null, "", location.pathname + location.search);
}

function initApprovals() {
  setInterval(pollApprovals, 15000);
  document.addEventListener("visibilitychange", pollApprovals);
  window.addEventListener("hashchange", openFromHash);
  navigator.serviceWorker?.addEventListener("message", (e) => {
    if (typeof e.data?.open !== "string") return;
    location.hash = e.data.open.split("#")[1] || "";
    pollApprovals();
  });
  document.addEventListener("click", (e) => {
    const t = (sel) => e.target.closest?.(sel);
    if (t("[data-set-approval]")) {
      const on = t("[data-set-approval]").dataset.setApproval === "on";
      if (on !== state.approvals.required) handleSetApproval(on);
    } else if (t("[data-decide-request]")) handleDecideRequest(t("[data-decide-request]"));
    else if (t("[data-cancel-request]")) handleCancelRequest(t("[data-cancel-request]").dataset.cancelRequest);
    else if (t("[data-dismiss-request]")) {
      forgetRequest(t("[data-dismiss-request]").dataset.dismissRequest);
      renderMyRequests();
    }
  });
}

// ---------- Rendering ----------
function renderHeaderAndStats() {
  const navUser = $("#nav-user");
  const navAdmin = $("#nav-admin");

  if (state.user) {
    const roleChip =
      state.role !== "staff"
        ? `<span class="role-chip ${esc(state.role)}">${esc(ROLE_LABELS[state.role] || state.role)}</span>`
        : "";
    navUser.innerHTML = `
      <div class="user-pill" title="${esc(displayAdminId(state.user.email))}">
        <span class="user-pill-email">${esc(displayAdminId(state.user.email))}</span>
        ${roleChip}
      </div>
      <button class="button secondary sm" id="btn-sign-out" type="button">Sign out</button>
    `;
    $("#btn-sign-out").addEventListener("click", handleSignOut);
  } else {
    navUser.innerHTML = `<button class="button secondary sm" id="btn-open-auth" type="button">Admin</button>`;
    $("#btn-open-auth").addEventListener("click", openAuthModal);
  }

  navAdmin.hidden = !isManagerPlus();
  if (!isManagerPlus() && state.view === "admin") {
    switchView("catalog");
  }

  const total = state.units.length;
  const available = state.units.filter(canTakeNow).length;
  const out = state.units.filter((u) => u.status === "checked_out").length;

  $("#stat-available").textContent = available;
  $("#stat-out").textContent = out;
  $("#count-out").textContent = out || "";
  $("#footer-status").textContent = `${available} ready · ${out} taken · ${total} total`;
}

function renderCategoryFilters() {
  const cats = ["all", ...new Set(state.equipment.map((e) => e.category).filter(Boolean))];
  const wrap = $("#category-filters");
  wrap.innerHTML = cats
    .map(
      (c) => `
      <button class="filter-pill ${state.category === c ? "active" : ""}" data-cat="${esc(c)}" type="button">
        ${c === "all" ? "All" : esc(c)}
      </button>`
    )
    .join("");
}

function renderCatalog() {
  renderCategoryFilters();
  const grid = $("#equipment-grid");
  const q = state.search.trim().toLowerCase();

  const filtered = state.equipment.filter((eq) => {
    if (state.category !== "all" && eq.category !== state.category) return false;
    const units = getUnitsByEquipment(eq.id);
    if (!q) return true;
    const haystack = [
      eq.name,
      eq.category,
      eq.description,
      ...units.map((u) => `${u.unit_label} ${u.serial_number}`),
      ...units
        .map((u) => getCheckoutById(u.active_checkout_id))
        .filter(Boolean)
        .map((c) => `${c.borrower_name} ${c.purpose}`),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });

  if (filtered.length === 0) {
    grid.innerHTML = `
      <div class="empty-state">
        <h3>Nothing found</h3>
        <p>${
          state.equipment.length === 0
            ? "No gear added yet."
            : "Try a different search or category."
        }</p>
      </div>`;
    return;
  }

  grid.innerHTML = filtered
    .map((eq) => {
      const units = getUnitsByEquipment(eq.id);
      const total = units.length;
      const avail = units.filter(canTakeNow).length;
      const out = units.filter((u) => u.status === "checked_out").length;

      let summary = `${avail} of ${total} ready`;
      if (total === 0) summary = "No units";
      else if (total === 1) summary = ""; // its one row below says it already

      const unitRows = units
        .map((u) => {
          const co = u.active_checkout_id ? getCheckoutById(u.active_checkout_id) : null;
          const isOut = u.status === "checked_out";
          const isReady = u.status === "available";
          const asked = isReady ? waitingRequest(u.id) : null;
          const late = co && isOverdue(co) ? overdueText(co) : "";
          const statusText = isOut ? late || "Taken" : asked ? "Requested" : isReady ? "Ready" : "In repair";
          const subText = isOut
            ? co
              ? `${esc(co.borrower_name)}${co.purpose ? ` · ${esc(co.purpose)}` : ""}`
              : ""
            : asked
              ? `${esc(asked.borrower_name)} · waiting for an admin`
              : "";

          const nextBooking = getBookingsForUnit(u.id)[0];
          const bookingNote = nextBooking
            ? `<span class="unit-booking-note">${icon("calendar")}${esc(nextBooking.borrower_name)} · ${esc(formatRange(nextBooking.start_at, nextBooking.end_at))}</span>`
            : "";
          const checkHtml =
            u.status === "maintenance"
              ? ""
              : `<label class="unit-check" aria-label="Select ${esc(eq.name)} ${esc(u.unit_label)}">
                   <input type="checkbox" data-select-unit="${esc(u.id)}" ${state.selected.has(u.id) ? "checked" : ""}>
                 </label>`;

          const btnHtml = asked
            ? ""
            : isReady
            ? `<button class="button primary sm" type="button" data-open-checkout="${esc(u.id)}">${takeWord()}</button>`
            : isOut
              ? `<button class="button return-btn sm" type="button" data-open-return="${esc(u.id)}">Return</button>`
              : "";

          return `
            <div class="unit-action-row">
              ${checkHtml}
              <div class="unit-action-info">
                <div class="unit-action-top">
                  <span class="dot ${late ? "late" : asked ? "checked_out" : esc(u.status)}"></span>
                  <span>${total > 1 ? `${esc(u.unit_label)} ` : ""}${statusText}</span>
                </div>
                ${subText ? `<span class="unit-action-sub">${subText}</span>` : ""}
                ${bookingNote}
              </div>
              ${btnHtml}
            </div>`;
        })
        .join("");

      return `
        <article class="equipment-card">
          <div class="card-media" data-open-eq="${esc(eq.id)}" aria-hidden="true">
            ${
              eq.photo_url
                ? `<img src="${esc(smallPhoto(eq.photo_url))}" alt="" loading="lazy">`
                : `<div class="card-placeholder">${icon("camera")}<span>No photo</span></div>`
            }
          </div>
          <div class="card-body">
            <div>
              <h3 class="card-title"><button type="button" data-open-eq="${esc(eq.id)}">${esc(eq.name)}</button></h3>
              <p class="card-sub">${esc(eq.category)}${summary ? ` · ${summary}` : ""}</p>
            </div>
            <div class="card-unit-actions">
              ${unitRows || `<span class="field-hint">No units yet</span>`}
            </div>
          </div>
        </article>`;
    })
    .join("");
}

function renderSelectBar() {
  const bar = $("#select-bar");
  const n = state.selected.size;
  bar.hidden = n === 0;
  document.body.classList.toggle("has-select-bar", n > 0);
  $("#select-count").textContent = n;
  const allReady = [...state.selected].every((id) => canTakeNow(getUnitById(id)));
  const takeBtn = $("#btn-select-take");
  takeBtn.textContent = takeWord();
  takeBtn.disabled = !allReady;
  takeBtn.title = allReady ? "" : "Some selected items are already taken or requested. You can still book them.";
}

function renderBookingsView() {
  const list = $("#bookings-list");
  const mine = loadBookingTokens();
  $("#count-bookings").textContent = state.bookings.length || "";

  if (!state.bookingsReady) {
    list.innerHTML = `<div class="empty-state"><h3>Booking isn't set up yet</h3><p>Run <code>supabase/bookings.sql</code> in the Supabase SQL editor once.</p></div>`;
    return;
  }
  if (state.bookings.length === 0) {
    list.innerHTML = `<div class="empty-state"><h3>No upcoming bookings</h3><p>On the Gear page, tick what you need and tap Book.</p></div>`;
    return;
  }

  list.innerHTML = state.bookings
    .map((b) => {
      const items = (b.booking_units || []).map((bu) => esc(unitLabel(bu.unit_id)));
      const live = new Date(b.start_at).getTime() <= Date.now();
      const canCancel = !!mine[b.id] || isManagerPlus();
      return `
        <article class="loan-card no-photo">
          <div class="loan-main">
            <div class="loan-head">
              <h3>${esc(b.borrower_name)}</h3>
              <span class="status-badge ${live ? "partial" : ""}">${live ? "Now" : "Upcoming"}</span>
            </div>
            <div class="loan-meta">
              <span>${esc(formatRange(b.start_at, b.end_at))}</span>
              ${b.purpose ? `<span>${esc(b.purpose)}</span>` : ""}
            </div>
            <div class="item-chips">${items.map((i) => `<span class="item-chip">${i}</span>`).join("")}</div>
          </div>
          ${canCancel ? `<div class="loan-actions"><button class="button danger sm" type="button" data-cancel-booking="${esc(b.id)}">Cancel</button></div>` : ""}
        </article>`;
    })
    .join("");
}

function photoThumb(value, label, caption, showLabel = true) {
  return `
    <button class="photo-thumb-btn" type="button" data-zoom-src="${esc(firstPhoto(value))}" data-zoom-caption="${esc(caption)}">
      <img src="${esc(smallPhoto(firstPhoto(value)))}" alt="Photo: ${esc(label.toLowerCase())}" loading="lazy">${photoBadge(value)}
      ${showLabel ? `<span class="photo-thumb-label">${esc(label)}</span>` : ""}
    </button>`;
}

function loanBadge(c) {
  if (c.returned_at) return `<span class="status-badge available">Returned</span>`;
  if (isOverdue(c)) return `<span class="status-badge overdue">${esc(overdueText(c))}</span>`;
  return `<span class="status-badge checked_out">${esc(dueText(c))}</span>`;
}

// One take, and its return once there is one. Used by Taken, History and the gear details.
function loanCard(c, { title, button = "" }) {
  const returner = c.returned_by_name || c.returned_by_email;
  return `
    <article class="loan-card ${isOverdue(c) ? "is-late" : ""}">
      <div class="photo-pair">
        ${photoThumb(c.checkout_photo_url, c.returned_at ? "Before" : "When taken", `Taken by ${c.borrower_name} · ${formatDateTime(c.checked_out_at)}`, !!c.return_photo_url)}
        ${c.return_photo_url ? photoThumb(c.return_photo_url, "After", `Returned by ${returner || c.borrower_name} · ${formatDateTime(c.returned_at)}`) : ""}
      </div>
      <div class="loan-main">
        <div class="loan-head"><h3>${esc(title)}</h3>${loanBadge(c)}</div>
        <p class="loan-who">${esc(c.borrower_name)}${c.purpose ? ` <span>· ${esc(c.purpose)}</span>` : ""}</p>
        <div class="loan-meta">
          <span>Taken ${esc(formatDateTime(c.checked_out_at))}</span>
          ${
            c.returned_at
              ? `<span>Returned ${esc(formatDateTime(c.returned_at))}${returner && returner !== c.borrower_name ? ` by ${esc(returner)}` : ""}</span>`
              : c.expected_return_at
                ? `<span>Due ${esc(formatDateTime(c.expected_return_at))}</span>`
                : ""
          }
        </div>
        ${saidHtml(c.returned_at ? "Before:" : "Condition:", c.checkout_condition)}
        ${c.returned_at ? saidHtml("After:", c.return_condition) : ""}
        ${c.checkout_notes ? `<p class="request-note">Note when taken: ${esc(c.checkout_notes)}</p>` : ""}
        ${c.return_notes ? `<p class="request-note">Note when returned: ${esc(c.return_notes)}</p>` : ""}
      </div>
      ${button ? `<div class="loan-actions">${button}</div>` : ""}
    </article>`;
}

function loanTitle(c) {
  return getUnitById(c.unit_id) ? unitLabel(c.unit_id) : getEquipmentById(c.equipment_id)?.name || "Deleted gear";
}

function renderCheckedOutView() {
  const list = $("#checked-out-list");
  const active = state.checkouts.filter((c) => !c.returned_at).sort((a, b) => isOverdue(b) - isOverdue(a)); // late gear first
  if (active.length === 0) {
    list.innerHTML = `
      <div class="empty-state">
        <h3>Everything is in the office</h3>
        <p>Nothing is out right now.</p>
      </div>`;
    return;
  }

  list.innerHTML = active
    .map((c) =>
      loanCard(c, {
        title: loanTitle(c),
        button: getUnitById(c.unit_id) ? `<button class="button secondary sm" type="button" data-open-return="${esc(c.unit_id)}">Return</button>` : "",
      })
    )
    .join("");
}

function renderHistoryView() {
  const list = $("#history-list");

  const q = state.historySearch.trim().toLowerCase();
  const rows = state.checkouts.filter((c) => {
    if (!q) return true;
    const eq = getEquipmentById(c.equipment_id);
    const unit = getUnitById(c.unit_id);
    return [
      eq?.name,
      unit?.unit_label,
      c.borrower_name,
      c.borrower_email,
      c.borrower_phone,
      c.purpose,
      c.checkout_notes,
      c.return_notes,
    ]
      .join(" ")
      .toLowerCase()
      .includes(q);
  });

  if (rows.length === 0) {
    list.innerHTML = `
      <div class="empty-state">
        <h3>${q ? "Nothing found" : "No history yet"}</h3>
        <p>${q ? "Try another name or item." : "Everything taken and returned will appear here, with its photos."}</p>
      </div>`;
    return;
  }

  list.innerHTML = rows.map((c) => loanCard(c, { title: loanTitle(c) })).join("");
}

function renderAdminView() {
  if (!isManagerPlus()) return;

  const permSummary = isMainAdmin()
    ? "Main admin: you can change everything, including who is on the team."
    : isAdminPlus()
      ? "Admin: add, edit and delete gear and logs."
      : "Manager: add and edit gear, and help with returns.";
  $("#admin-role-summary").textContent = permSummary;
  renderLateAlertButton();
  renderRequestsTab();

  const rolesTabBtn = $("#admin-subtab-roles");
  if (rolesTabBtn) rolesTabBtn.hidden = !isMainAdmin();
  if (!isMainAdmin() && state.adminTab === "roles") {
    switchAdminTab("equipment");
  }

  // Subtab 1: Equipment & Units
  const eqWrap = $("#admin-tab-equipment");
  if (state.equipment.length === 0) {
    eqWrap.innerHTML = `<div class="empty-state"><h3>No gear yet</h3><p>Tap “+ Add gear” above to add your first camera, lens or mic.</p></div>`;
  } else {
    eqWrap.innerHTML = `
      <div class="panel table-wrap">
        <table>
          <thead>
            <tr>
              <th>Gear</th>
              <th>Units</th>
              <th class="cell-actions">Actions</th>
            </tr>
          </thead>
          <tbody>
            ${state.equipment
              .map((eq) => {
                const units = getUnitsByEquipment(eq.id);
                const unitsHtml = units
                  .map((u) => {
                    const repairBtn =
                      u.status === "maintenance"
                        ? `<button class="button ghost sm" type="button" data-set-unit-status="${esc(u.id)}" data-next-status="available">Mark repaired</button>`
                        : u.status === "available"
                          ? `<button class="button ghost sm" type="button" data-set-unit-status="${esc(u.id)}" data-next-status="maintenance">Needs repair</button>`
                          : "";
                    const statusText = { available: "Ready", checked_out: "Taken", maintenance: "In repair" }[u.status] || "";
                    return `
                    <div class="admin-unit">
                      <span class="dot ${esc(u.status)}"></span>
                      <strong>${esc(u.unit_label)}</strong>
                      <span class="muted">${statusText}</span>
                      ${u.serial_number ? `<span class="field-hint">${esc(u.serial_number)}</span>` : ""}
                      <span class="condition-pill ${esc(u.condition)}">${esc(u.condition)}</span>
                      <span class="unit-buttons">
                        ${repairBtn}
                        <button class="button ghost sm" type="button" data-edit-unit="${esc(u.id)}">Edit</button>
                        ${
                          isAdminPlus() && u.status !== "checked_out"
                            ? `<button class="button ghost sm is-danger" type="button" data-delete-unit="${esc(u.id)}">Delete</button>`
                            : ""
                        }
                      </span>
                    </div>`;
                  })
                  .join("");

                return `
                  <tr>
                    <td>
                      <div class="gear-cell">
                        ${
                          eq.photo_url
                            ? `<img src="${esc(smallPhoto(eq.photo_url))}" alt="" loading="lazy">`
                            : `<span class="no-img"></span>`
                        }
                        <div>
                          <strong>${esc(eq.name)}</strong>
                          <div class="field-hint">${esc(eq.category)}${eq.description ? ` · ${esc(eq.description.slice(0, 70))}` : ""}</div>
                        </div>
                      </div>
                    </td>
                    <td class="is-wide">
                      ${unitsHtml || `<span class="field-hint">No units</span>`}
                    </td>
                    <td class="cell-actions">
                      <button class="button ghost sm" type="button" data-add-unit="${esc(eq.id)}">+ Unit</button>
                      <button class="button secondary sm" type="button" data-edit-eq="${esc(eq.id)}">Edit</button>
                      ${
                        isAdminPlus()
                          ? `<button class="button danger sm" type="button" data-delete-eq="${esc(eq.id)}">Delete</button>`
                          : ""
                      }
                    </td>
                  </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;
  }

  // Subtab 2: Roles (Main Admin only)
  const rolesWrap = $("#admin-tab-roles");
  if (!isMainAdmin()) {
    rolesWrap.innerHTML = "";
  } else {
    const sortedRoles = [...state.roles].sort((a, b) => {
      const rank = { main_admin: 0, admin: 1, manager: 2 };
      return (rank[a.role] ?? 9) - (rank[b.role] ?? 9);
    });

    rolesWrap.innerHTML = `
      <div class="admin-grid">
        <div class="panel">
          <h3>Add an admin or manager</h3>
          <p class="field-hint">
            Choose an ID (or Gmail) and a password for them. They can sign in right away.
          </p>
          <form id="form-add-role" class="form-row">
            <div class="field">
              <label for="role-email">ID or Gmail *</label>
              <input id="role-email" type="text" required placeholder="e.g. ramesh or teammate@gmail.com">
            </div>
            <div class="field">
              <label for="role-level">Role *</label>
              <select id="role-level">
                <option value="admin">Admin: edit and delete gear and logs</option>
                <option value="manager">Manager: add and edit gear, handle returns</option>
              </select>
            </div>
            <div class="field">
              <label for="role-password">Password (at least 6 characters) *</label>
              <input id="role-password" type="password" minlength="6" required placeholder="Set their login password">
            </div>
            <div class="field">
              <label for="role-notify-email">Alert Gmail (if ID is not an email)</label>
              <input id="role-notify-email" type="email" placeholder="Optional">
            </div>
            <label class="checkbox-row is-full">
              <input type="checkbox" id="role-notify-on" checked>
              <span>Email this person when someone takes gear</span>
            </label>
            <div class="is-full">
              <button class="button primary sm" type="submit">Add to team</button>
              <span id="role-form-error" class="inline-error" hidden></span>
            </div>
          </form>
        </div>
        <div class="panel table-wrap">
          <h3>Team</h3>
          <p class="field-hint">Choose who gets an email alert when gear is taken.</p>
          <table>
            <thead>
              <tr>
                <th>ID or Gmail</th>
                <th>Role</th>
                <th>Email alerts</th>
                <th class="cell-actions">Actions</th>
              </tr>
            </thead>
            <tbody>
              ${sortedRoles
                .map((r) => {
                  const locked = r.email === MAIN_ADMIN_EMAIL || r.role === "main_admin";
                  const alertTarget =
                    (r.notification_email || "").trim() ||
                    (!r.email.endsWith(`@${ID_DOMAIN}`) ? r.email : "");
                  const isOn = Boolean(r.notify_on_take);
                  return `
                    <tr>
                      <td>
                        <strong>${esc(displayAdminId(r.email))}</strong>
                        ${
                          r.notification_email
                            ? `<div class="field-hint">Alert mail: ${esc(r.notification_email)}</div>`
                            : r.email.endsWith(`@${ID_DOMAIN}`)
                              ? `<div class="field-hint">No alert email set</div>`
                              : ""
                        }
                      </td>
                      <td><span class="role-chip ${esc(r.role)}">${esc(ROLE_LABELS[r.role] || r.role)}</span></td>
                      <td>
                        <div class="unit-buttons">
                          <button class="button secondary sm" aria-pressed="${isOn}" type="button" data-toggle-notify="${esc(r.email)}" data-next-notify="${isOn ? "false" : "true"}" ${!alertTarget && !isOn ? 'title="Set alert email first"' : ""}>
                            ${isOn ? "On" : "Off"}
                          </button>
                          <button class="button ghost sm" type="button" data-edit-notify-email="${esc(r.email)}" data-current-notify-email="${esc(alertTarget)}">
                            ${alertTarget ? "Edit email" : "Set email"}
                          </button>
                        </div>
                      </td>
                      <td class="cell-actions">
                        ${
                          locked
                            ? `<span class="field-hint">Can't be changed</span>`
                            : `
                              <button class="button secondary sm" type="button" data-reset-pw="${esc(r.email)}">Reset password</button>
                              <button class="button secondary sm" type="button" data-toggle-role="${esc(r.email)}" data-next-role="${r.role === "admin" ? "manager" : "admin"}">
                                Make ${r.role === "admin" ? "manager" : "admin"}
                              </button>
                              <button class="button danger sm" type="button" data-remove-role="${esc(r.email)}">Remove</button>`
                        }
                      </td>
                    </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </div>`;

    const roleForm = $("#form-add-role");
    if (roleForm) roleForm.addEventListener("submit", handleAddRole);
  }

  // Subtab 3: Checkout Records
  const recWrap = $("#admin-tab-records");
  if (state.checkouts.length === 0) {
    recWrap.innerHTML = `<div class="empty-state"><h3>No logs yet</h3></div>`;
  } else {
    recWrap.innerHTML = `
      <div class="panel table-wrap">
        <table>
          <thead>
            <tr>
              <th>Gear</th>
              <th>Borrower</th>
              <th>Status</th>
              <th>Photos</th>
              <th class="cell-actions">Actions</th>
            </tr>
          </thead>
          <tbody>
            ${state.checkouts
              .slice(0, 100)
              .map((c) => {
                const eq = getEquipmentById(c.equipment_id);
                const unit = getUnitById(c.unit_id);
                const returned = Boolean(c.returned_at);
                return `
                  <tr>
                    <td>
                      <strong>${esc(eq?.name || "Equipment")}</strong>
                      <div class="field-hint">${esc(unit?.unit_label || "")} · ${esc(formatDateTime(c.checked_out_at))}</div>
                    </td>
                    <td>
                      <div>${esc(c.borrower_name)}</div>
                      ${c.purpose ? `<div class="field-hint">${esc(c.purpose)}</div>` : ""}
                    </td>
                    <td>
                      ${loanBadge(c)}
                    </td>
                    <td>
                      <div class="unit-buttons">
                        <button class="button ghost sm" type="button" data-zoom-src="${esc(firstPhoto(c.checkout_photo_url))}" data-zoom-caption="Taken by ${esc(c.borrower_name)}">Before</button>
                        ${
                          c.return_photo_url
                            ? `<button class="button ghost sm" type="button" data-zoom-src="${esc(firstPhoto(c.return_photo_url))}" data-zoom-caption="Returned">After</button>`
                            : ""
                        }
                      </div>
                    </td>
                    <td class="cell-actions">
                      ${
                        !returned && unit
                          ? `<button class="button secondary sm" type="button" data-open-return="${esc(unit.id)}">Return</button>`
                          : ""
                      }
                      ${
                        isAdminPlus()
                          ? `<button class="button secondary sm" type="button" data-edit-record="${esc(c.id)}">Edit</button>
                             <button class="button danger sm" type="button" data-delete-record="${esc(c.id)}">Delete</button>`
                          : ""
                      }
                    </td>
                  </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;
  }
}

function renderDetailModal(equipmentId) {
  const eq = getEquipmentById(equipmentId);
  if (!eq) return;
  state.openDetailId = equipmentId;

  const units = getUnitsByEquipment(eq.id);

  $("#detail-category").textContent = eq.category;
  $("#detail-title").textContent = eq.name;

  const unitBlocks = units
    .map((u) => {
      const activeCo = u.active_checkout_id ? getCheckoutById(u.active_checkout_id) : null;

      let actionBtn = "";
      if (u.status === "available" && !canTakeNow(u)) {
        actionBtn = `<span class="status-badge partial">Requested by ${esc(waitingRequest(u.id).borrower_name)}</span>`;
      } else if (u.status === "available") {
        actionBtn = `<button class="button primary sm" type="button" data-open-checkout="${esc(u.id)}">${takeWord()}</button>`;
      } else if (u.status === "checked_out") {
        actionBtn = `<button class="button return-btn sm" type="button" data-open-return="${esc(u.id)}">Return</button>`;
      } else {
        actionBtn = isManagerPlus()
          ? `<button class="button primary sm" type="button" data-set-unit-status="${esc(u.id)}" data-next-status="available">Mark repaired</button>`
          : `<span class="status-badge">In repair</span>`;
      }

      const borrowerHtml =
        u.status === "checked_out" && activeCo
          ? `
              <div class="borrower-box">
                <div class="borrower-details">
                  <strong>${esc(activeCo.borrower_name)}</strong>
                  <span>Taken ${esc(formatDateTime(activeCo.checked_out_at))}${activeCo.expected_return_at ? ` · due ${esc(formatDateTime(activeCo.expected_return_at))}` : ""}</span>
                  ${activeCo.purpose ? `<span>${esc(activeCo.purpose)}</span>` : ""}
                  ${activeCo.checkout_notes ? `<span>Note: ${esc(activeCo.checkout_notes)}</span>` : ""}
                </div>
                ${photoThumb(activeCo.checkout_photo_url, "When taken", `Taken by ${activeCo.borrower_name}`, false)}
              </div>`
          : "";

      return `
        <div class="unit-card">
          <div class="unit-header">
            <div class="unit-title">
              <span class="dot ${esc(u.status)}"></span>
              <span>Unit ${esc(u.unit_label)}</span>
              ${u.serial_number ? `<span class="field-hint">${esc(u.serial_number)}</span>` : ""}
              <span class="condition-pill ${esc(u.condition)}">${esc(u.condition)}</span>
            </div>
            <div class="unit-buttons">
              ${isManagerPlus() ? `<button class="button ghost sm" type="button" data-edit-unit="${esc(u.id)}">Edit</button>` : ""}
              ${actionBtn}
            </div>
          </div>
          ${u.notes ? `<p class="unit-note">Note: ${esc(u.notes)}</p>` : ""}
          ${borrowerHtml}
        </div>`;
    })
    .join("");

  const historyForEq = state.checkouts.filter((c) => c.equipment_id === eq.id).slice(0, 6);

  const historyHtml = historyForEq.length
    ? `<div class="detail-history">
        <h3 class="scan-h">Recent use</h3>
        <div class="loan-list">${historyForEq.map((c) => loanCard(c, { title: units.length > 1 ? `${getUnitById(c.unit_id)?.unit_label || ""} ${c.borrower_name}`.trim() : c.borrower_name })).join("")}</div>
      </div>`
    : "";

  $("#detail-body").innerHTML = `
    ${
      eq.photo_url
        ? `<img src="${esc(eq.photo_url)}" alt="${esc(eq.name)}" class="detail-photo">`
        : ""
    }
    ${eq.description ? `<p class="detail-desc">${esc(eq.description)}</p>` : ""}
    <div class="detail-head">
      <h3>${units.length === 1 ? "1 unit" : `${units.length} units`}</h3>
      ${
        isManagerPlus()
          ? `<div class="unit-buttons">
              <button class="button secondary sm" type="button" data-add-unit="${esc(eq.id)}">+ Unit</button>
              <button class="button secondary sm" type="button" data-edit-eq="${esc(eq.id)}">Edit gear</button>
            </div>`
          : ""
      }
    </div>
    <div class="unit-list">${unitBlocks || `<p class="field-hint">No units registered for this gear yet.</p>`}</div>
    ${historyHtml}
  `;

  const dialog = $("#modal-detail");
  if (!dialog.open) dialog.showModal();
}

function renderAll() {
  renderHeaderAndStats();
  renderCatalog();
  renderSelectBar();
  renderBookingsView();
  renderCheckedOutView();
  renderHistoryView();
  renderAdminView();
  renderMyRequests();
  if (state.openDetailId && $("#modal-detail").open) {
    if (getEquipmentById(state.openDetailId)) {
      renderDetailModal(state.openDetailId);
    } else {
      $("#modal-detail").close();
    }
  }
}

async function refreshAll() {
  try {
    await loadSessionAndProfile();
    renderWhoami();
    await loadInventoryData();
    renderAll();
  } catch (err) {
    console.error(err);
    $("#footer-status").textContent = "Connection error";
    toast(err.message || "Failed to load inventory data.", "error");
  }
}

// ---------- Navigation ----------
function switchView(view) {
  state.view = view;
  $$(".nav-tab").forEach((btn) =>
    btn.classList.toggle("active", btn.dataset.view === view)
  );
  $("#view-catalog").hidden = view !== "catalog";
  $("#view-checked-out").hidden = view !== "checked-out";
  $("#view-bookings").hidden = view !== "bookings";
  $("#view-history").hidden = view !== "history";
  $("#view-admin").hidden = view !== "admin";
}

function switchAdminTab(tab) {
  state.adminTab = tab;
  $$("[data-admin-tab]").forEach((btn) =>
    btn.classList.toggle("active", btn.dataset.adminTab === tab)
  );
  $("#admin-tab-equipment").hidden = tab !== "equipment";
  $("#admin-tab-roles").hidden = tab !== "roles";
  $("#admin-tab-records").hidden = tab !== "records";
  $("#admin-tab-requests").hidden = tab !== "requests";
}

// ---------- Auth Flows (ID + Password) ----------
function openAuthModal() {
  $("#form-auth-login").reset();
  showInline($("#auth-error"), "");
  $("#modal-auth").showModal();
  $("#auth-id").focus();
}

async function handlePasswordLogin(e) {
  e.preventDefault();
  const email = normalizeAdminId($("#auth-id").value);
  const password = $("#auth-password").value;
  const errEl = $("#auth-error");
  const btn = $("#btn-login-submit");

  showInline(errEl, "");
  btn.disabled = true;
  btn.textContent = "Signing in…";

  try {
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    if (error) throw error;
    $("#modal-auth").close();
    toast("Signed in.", "success");
    await refreshAll();
    if (isManagerPlus()) switchView("admin");
  } catch (err) {
    showInline(
      errEl,
      err.message?.includes("Invalid login credentials")
        ? "Wrong ID or password."
        : err.message || "Sign in failed."
    );
  } finally {
    btn.disabled = false;
    btn.textContent = "Sign in";
  }
}

function openPasswordModal(targetEmail) {
  $("#form-set-password").reset();
  showInline($("#pw-error"), "");
  const isSelf = targetEmail === (state.user?.email || "").toLowerCase();
  $("#pw-target-email").value = targetEmail;
  $("#pw-modal-title").textContent = isSelf ? "Change my password" : "Reset password";
  $("#pw-target-note").textContent = isSelf
    ? `Update login password for ${displayAdminId(targetEmail)}.`
    : `Set a new login password for ${displayAdminId(targetEmail)}. They can sign in immediately with it.`;
  $("#modal-password").showModal();
  $("#pw-new").focus();
}

async function handleSavePassword(e) {
  e.preventDefault();
  const targetEmail = $("#pw-target-email").value;
  const password = $("#pw-new").value;
  const confirmPw = $("#pw-confirm").value;
  const errEl = $("#pw-error");
  const btn = $("#btn-save-pw");

  showInline(errEl, "");
  if (password.length < 6) {
    showInline(errEl, "Password must be at least 6 characters.");
    return;
  }
  if (password !== confirmPw) {
    showInline(errEl, "Passwords do not match.");
    return;
  }

  btn.disabled = true;
  btn.textContent = "Saving…";

  try {
    const { error } = await supabase.rpc("admin_set_member_password", {
      p_identifier: targetEmail,
      p_password: password,
    });
    if (error) throw error;
    $("#modal-password").close();
    toast(`Password updated for ${displayAdminId(targetEmail)}.`, "success");
  } catch (err) {
    showInline(errEl, err.message || "Could not update password.");
  } finally {
    btn.disabled = false;
    btn.textContent = "Save password";
  }
}

async function handleSignOut() {
  await supabase.auth.signOut();
  toast("Signed out.");
  await refreshAll();
}

// ---------- Checkout & Return Flows ----------
// photos: the scan photo, when the Take comes from Scan (one photo does both jobs)
async function openCheckoutModal(unitIds, photos = []) {
  takeQueue = (Array.isArray(unitIds) ? unitIds : [unitIds]).filter((id) => canTakeNow(getUnitById(id)));
  const unit = getUnitById(takeQueue[0]);
  const eq = unit ? getEquipmentById(unit.equipment_id) : null;
  if (!unit || !eq) return;
  const multi = takeQueue.length > 1;

  const saved = loadSavedStaff();
  $("#form-checkout").reset();
  $("#co-unit-id").value = unit.id;
  $("#checkout-title").textContent = multi
    ? `${takeWord()} ${takeQueue.length} items`
    : `${takeWord()} ${unitLabel(unit.id)}`;
  renderTakeMode();
  const chips = $("#co-items");
  chips.hidden = !multi;
  chips.innerHTML = multi
    ? takeQueue.map((id) => `<span class="item-chip">${esc(unitLabel(id))}</span>`).join("")
    : "";
  await prepareIdentity("co", saved.name);

  resetPhotoWidget("co");
  photos.forEach((f) => setSelectedPhoto("co", f));
  $("#co-photo-note").hidden = photos.length === 0;
  showInline($("#co-error"), "");
  // a return time is always needed (that's what the reminders are for): suggest 6 pm today, or tomorrow
  const suggest = new Date();
  suggest.setHours(18, 0, 0, 0);
  if (suggest.getTime() < Date.now() + 3600000) suggest.setDate(suggest.getDate() + 1);
  $("#co-expected").value = toLocalInputValue(suggest);
  $("#co-expected").min = toLocalInputValue(new Date());
  syncAllDtDisplays();
  $("#modal-checkout").showModal();
}

function renderTakeMode() {
  $("#co-approval-note").hidden = !mustAsk();
  $("#btn-submit-checkout").textContent = mustAsk() ? "Send request" : "Take gear";
}

async function handleCheckoutSubmit(e) {
  e.preventDefault();
  const errEl = $("#co-error");
  const btn = $("#btn-submit-checkout");
  showInline(errEl, "");

  const files = photoState.co.files;
  if (files.length === 0) {
    showInline(errEl, "Please take a photo of the gear before taking it.");
    return;
  }
  const condition = $("#co-condition").value.trim();
  if (condition.length < 2) {
    showInline(errEl, "Please describe the condition of the gear in your own words.");
    return;
  }

  const expectedVal = $("#co-expected").value;
  if (!expectedVal) {
    showInline(errEl, "Please set when you'll bring it back, so we can remind you.");
    return;
  }
  const expectedIso = new Date(expectedVal).toISOString();
  for (const id of takeQueue) {
    const conflict = takeConflict(id, expectedIso);
    if (conflict) {
      showInline(errEl, conflict);
      return;
    }
  }

  btn.disabled = true;
  let doneCount = 0;
  const totalCount = takeQueue.length;
  const takenIds = [];
  const takenNames = [];

  try {
    // first await after the tap: the only moment browsers let us ask to send reminders
    const pushState = await ensurePushPermission();
    btn.textContent = "Verifying…";
    const name = await resolveName("co");
    await loadApprovals(); // an admin may have changed the switch since this page loaded
    btn.textContent = "Checking photo…";
    await checkPhotosShowGear(files, [...new Set(takeQueue.map((id) => getUnitById(id)?.equipment_id).filter(Boolean))], "taking");
    btn.textContent = files.length > 1 ? `Uploading ${files.length} photos…` : "Uploading photo…";
    const photoUrl = (await Promise.all(files.map((f) => uploadPhoto(f, "checkouts")))).join("\n");

    if (mustAsk()) {
      btn.textContent = "Sending request…";
      const { data: sent, error } = await supabase.rpc("request_take", {
        p_unit_ids: takeQueue,
        p_borrower_name: name,
        p_checkout_condition: condition,
        p_checkout_notes: "",
        p_checkout_photo_url: photoUrl,
        p_purpose: $("#co-purpose").value.trim(),
        p_expected_return_at: expectedIso,
      });
      if (error) throw error;
      saveRequestTokens({ ...loadRequestTokens(), [sent.id]: sent.token });
      takeQueue.forEach((id) => state.selected.delete(id));
      saveStaffInfo({ name });
      $("#modal-checkout").close();
      await refreshAll();
      window.scrollTo({ top: 0, behavior: "smooth" }); // the answer appears at the top
      const willNotify = pushState === "granted" && (await linkPushReminders([], sent));
      toast(willNotify ? "Request sent. We'll notify you when an admin answers." : "Request sent. The answer will show at the top of this page.", "success");
      return;
    }

    for (const unitId of [...takeQueue]) {
      btn.textContent = takeQueue.length > 1 ? `Recording ${doneCount + 1} of ${totalCount}…` : "Recording checkout…";
      const { data: checkoutRow, error } = await supabase.rpc("checkout_unit", {
        p_unit_id: unitId,
        p_borrower_name: name,
        p_borrower_phone: "",
        p_checkout_condition: condition,
        p_checkout_notes: "",
        p_checkout_photo_url: photoUrl,
        p_purpose: $("#co-purpose").value.trim(),
        p_expected_return_at: expectedIso,
        p_borrower_email: "",
      });
      if (error) throw new Error(`${unitLabel(unitId)}: ${error.message}`);
      doneCount += 1;
      state.selected.delete(unitId);
      takeQueue = takeQueue.filter((id) => id !== unitId); // so a retry only covers what is left

      if (checkoutRow?.id) {
        takenIds.push(checkoutRow.id);
        takenNames.push(getEquipmentById(getUnitById(unitId)?.equipment_id)?.name || "gear");
      }
    }

    saveStaffInfo({ name });
    $("#modal-checkout").close();
    toast(doneCount > 1 ? `${doneCount} items taken.` : "Taken. Your photo is saved.", "success");
    await refreshAll();
    if (pushState === "granted" && (await linkPushReminders(takenIds))) {
      toast("Reminders are on: we'll notify you when it's due, even if the page is closed.", "success");
    } else {
      showNoReminderNotice(expectedIso, takenNames, pushState === "granted" ? "failed" : pushState);
    }
  } catch (err) {
    showInline(errEl, doneCount > 0 ? `Took ${doneCount} of ${totalCount}. ${err.message}` : err.message || "Checkout failed.");
    refreshAll(); // someone else may have taken or requested it meanwhile
  } finally {
    btn.disabled = false;
    renderTakeMode();
  }
}

function toLocalInputValue(d) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

async function openBookModal() {
  if (!state.bookingsReady) {
    toast("Booking isn't set up yet. Run supabase/bookings.sql in Supabase once.", "error");
    return;
  }
  const ids = [...state.selected].filter((id) => getUnitById(id) && getUnitById(id).status !== "maintenance");
  if (ids.length === 0) return;

  const saved = loadSavedStaff();
  $("#form-book").reset();
  $("#bk-items").innerHTML = ids.map((id) => `<span class="item-chip">${esc(unitLabel(id))}</span>`).join("");
  $("#book-title").textContent = ids.length > 1 ? `Book ${ids.length} items` : "Book gear";

  const start = new Date(Date.now() + 2 * 86400000);
  start.setHours(9, 0, 0, 0);
  const end = new Date(start.getTime() + 86400000);
  end.setHours(18, 0, 0, 0);
  $("#bk-start").value = toLocalInputValue(start);
  $("#bk-end").value = toLocalInputValue(end);
  $("#bk-start").min = toLocalInputValue(new Date());
  syncAllDtDisplays();

  await prepareIdentity("bk", saved.name);
  showInline($("#bk-error"), "");
  $("#modal-book").dataset.units = JSON.stringify(ids);
  $("#modal-book").showModal();
}

async function handleBookSubmit(e) {
  e.preventDefault();
  const errEl = $("#bk-error");
  const btn = $("#btn-submit-book");
  showInline(errEl, "");

  const start = new Date($("#bk-start").value);
  const end = new Date($("#bk-end").value);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end <= start) {
    showInline(errEl, "The return time must be after the start time.");
    return;
  }

  btn.disabled = true;
  try {
    btn.textContent = "Verifying…";
    const name = await resolveName("bk");
    btn.textContent = "Booking…";
    const ids = JSON.parse($("#modal-book").dataset.units || "[]");
    const { data, error } = await supabase.rpc("create_booking", {
      p_unit_ids: ids,
      p_borrower_name: name,
      p_purpose: $("#bk-purpose").value.trim(),
      p_start_at: start.toISOString(),
      p_end_at: end.toISOString(),
    });
    if (error) throw error;

    if (data?.id && data?.cancel_token) saveBookingToken(data.id, data.cancel_token);
    saveStaffInfo({ name });
    ids.forEach((id) => state.selected.delete(id));
    $("#modal-book").close();
    toast(`Booked for ${formatDateTime(start.toISOString())}.`, "success");
    switchView("bookings");
    await refreshAll();
  } catch (err) {
    showInline(errEl, err.message || "Booking failed.");
  } finally {
    btn.disabled = false;
    btn.textContent = "Book gear";
  }
}

async function handleCancelBooking(bookingId) {
  if (!confirm("Cancel this booking?")) return;
  const { error } = await supabase.rpc("cancel_booking", {
    p_booking_id: bookingId,
    p_token: loadBookingTokens()[bookingId] || null,
  });
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast("Booking cancelled.", "success");
  await refreshAll();
}

// Several units can be returned together (from Scan). photos: the scan photo, used as the return photo.
async function openReturnModal(unitIds, photos = []) {
  returnQueue = (Array.isArray(unitIds) ? unitIds : [unitIds]).filter((id) => getCheckoutById(getUnitById(id)?.active_checkout_id));
  if (!returnQueue.length) return;
  const firstCo = getCheckoutById(getUnitById(returnQueue[0]).active_checkout_id);

  const saved = loadSavedStaff();
  $("#form-return").reset();
  await prepareIdentity("ret", saved.name || firstCo.borrower_name);
  resetPhotoWidget("ret");
  photos.forEach((f) => setSelectedPhoto("ret", f));
  $("#ret-photo-note").hidden = photos.length === 0;
  showInline($("#ret-error"), "");
  renderReturnSummary();
  $("#modal-return").showModal();
}

// Other units of the same gear that are out too: identical units are interchangeable, but each
// record belongs to whoever took it, so let the person say whose one this is.
function returnAlternatives(unitId) {
  const unit = getUnitById(unitId);
  return state.units.filter(
    (u) => u.equipment_id === unit.equipment_id && u.id !== unitId && !returnQueue.includes(u.id) && getCheckoutById(u.active_checkout_id)
  );
}

function renderReturnSummary() {
  const first = getUnitById(returnQueue[0]);
  $("#return-title").textContent =
    returnQueue.length > 1 ? `Return ${returnQueue.length} items` : first ? `Return ${unitLabel(first.id)}` : "Return gear";
  $("#ret-before-summary").innerHTML = returnQueue
    .map((id, i) => {
      const unit = getUnitById(id);
      const eq = getEquipmentById(unit.equipment_id);
      const co = getCheckoutById(unit.active_checkout_id);
      const others = returnAlternatives(id);
      const whose = (u) => {
        const c = getCheckoutById(u.active_checkout_id);
        return `${c.borrower_name} (since ${formatDateTime(c.checked_out_at)})`;
      };
      const picker = others.length
        ? `<label class="field-hint ret-whose">Whose ${esc(eq.name)} is this?
             <select data-ret-swap="${i}">${[unit, ...others].map((u) => `<option value="${esc(u.id)}" ${u.id === id ? "selected" : ""}>${esc(whose(u))}</option>`).join("")}</select>
           </label>`
        : "";
      return `
      <div class="borrower-box">
        <div class="borrower-details">
          <strong>${returnQueue.length > 1 ? `${esc(unitLabel(id))} · ` : ""}Taken by ${esc(co.borrower_name)}</strong>
          ${co.purpose ? `<span>${esc(co.purpose)}</span>` : ""}
          <span>Condition when taken: “${esc(co.checkout_condition)}”</span>
          ${picker}
        </div>
        ${photoThumb(co.checkout_photo_url, "Before", `Taken by ${co.borrower_name}`)}
      </div>`;
    })
    .join("") + returnLeftoverNote();
}

// Shown in the Return form: items from the same Take that are not part of this return.
function returnLeftoverNote() {
  const left = takenWith(returnQueue);
  return left.length
    ? `<p class="ret-leftover">Taken at the same time and still out: <strong>${esc(countedNames(left))}</strong>. Only what's listed above is returned now.</p>`
    : "";
}

async function handleReturnSubmit(e) {
  e.preventDefault();
  const errEl = $("#ret-error");
  const btn = $("#btn-submit-return");
  showInline(errEl, "");

  const files = photoState.ret.files;
  if (files.length === 0) {
    showInline(errEl, "Please take a photo of the gear before returning it.");
    return;
  }
  const condition = $("#ret-condition").value.trim();
  if (condition.length < 2) {
    showInline(errEl, "Please describe the condition of the gear in your own words.");
    return;
  }

  btn.disabled = true;
  const total = returnQueue.length;
  let done = 0;

  try {
    btn.textContent = "Verifying…";
    const returnedBy = await resolveName("ret");
    btn.textContent = "Checking photo…";
    await checkPhotosShowGear(files, [...new Set(returnQueue.map((id) => getUnitById(id)?.equipment_id).filter(Boolean))], "returning");
    btn.textContent = files.length > 1 ? `Uploading ${files.length} photos…` : "Uploading photo…";
    const photoUrl = (await Promise.all(files.map((f) => uploadPhoto(f, "checkouts")))).join("\n");

    for (const unitId of [...returnQueue]) {
      btn.textContent = total > 1 ? `Returning ${done + 1} of ${total}…` : "Submitting return…";
      const { error } = await supabase.rpc("return_unit", {
        p_unit_id: unitId,
        p_return_condition: condition,
        p_return_notes: "",
        p_return_photo_url: photoUrl,
        p_mark_maintenance: $("#ret-maintenance").checked,
        p_returned_by_name: returnedBy,
      });
      if (error) throw new Error(total > 1 ? `${unitLabel(unitId)}: ${error.message}` : error.message);
      done += 1;
      returnQueue = returnQueue.filter((id) => id !== unitId); // so a retry only covers what is left
    }

    $("#modal-return").close();
    toast(total > 1 ? `${total} items returned.` : "Equipment returned and logged with condition photo.", "success");
    await refreshAll();
  } catch (err) {
    showInline(errEl, done > 0 ? `Returned ${done} of ${total}. ${err.message}` : err.message || "Return failed.");
    if (done > 0) refreshAll().then(renderReturnSummary);
  } finally {
    btn.disabled = false;
    btn.textContent = "Return gear";
  }
}

// ---------- Admin CRUD Flows ----------
function openEquipmentForm(equipmentId = null) {
  $("#form-equipment").reset();
  resetPhotoWidget("eq");
  showInline($("#eq-error"), "");
  resetEnrolVideo(equipmentId);
  loadSameList(equipmentId);

  if (equipmentId) {
    const eq = getEquipmentById(equipmentId);
    if (!eq) return;
    $("#eq-form-title").textContent = `Edit ${eq.name}`;
    $("#eq-id").value = eq.id;
    $("#eq-name").value = eq.name;
    $("#eq-category").value = eq.category;
    $("#eq-desc").value = eq.description || "";
    $("#eq-initial-units-wrap").hidden = true;
    if (eq.photo_url) $("#eq-current-photo img").src = smallPhoto(eq.photo_url);
    $("#eq-current-photo").hidden = !eq.photo_url;
  } else {
    $("#eq-current-photo").hidden = true;
    $("#eq-form-title").textContent = "Add gear";
    $("#eq-id").value = "";
    $("#eq-unit-count").value = "1";
    $("#eq-initial-units-wrap").hidden = false;
  }
  $("#modal-equipment-form").showModal();
}

async function handleSaveEquipment(e) {
  e.preventDefault();
  const errEl = $("#eq-error");
  const btn = $("#btn-save-equipment");
  showInline(errEl, "");
  btn.disabled = true;
  btn.textContent = "Saving…";

  try {
    const id = $("#eq-id").value;
    const file = photoState.eq.file;
    let photoUrl = id ? getEquipmentById(id)?.photo_url || null : null;
    if (file) {
      photoUrl = await uploadPhoto(file, "equipment");
    }

    const payload = {
      name: $("#eq-name").value.trim(),
      category: $("#eq-category").value,
      description: $("#eq-desc").value.trim(),
      photo_url: photoUrl,
    };

    if (id) {
      const { error } = await supabase.from("equipment").update(payload).eq("id", id);
      if (error) throw error;
      toast("Equipment updated.", "success");
      await submitEnrolVideo(id, btn);
      await submitGroups(id);
    } else {
      const { data: created, error } = await supabase
        .from("equipment")
        .insert({ ...payload, created_by: state.user.id })
        .select()
        .single();
      if (error) throw error;

      const count = Math.max(1, Math.min(50, parseInt($("#eq-unit-count").value, 10) || 1));
      const unitRows = Array.from({ length: count }, (_, idx) => ({
        equipment_id: created.id,
        unit_label: `#${idx + 1}`,
        status: "available",
        condition: "good",
      }));
      const { error: uErr } = await supabase.from("equipment_units").insert(unitRows);
      if (uErr) throw uErr;
      toast(`Added ${payload.name} with ${count} unit${count > 1 ? "s" : ""}.`, "success");
      await submitEnrolVideo(created.id, btn);
      await submitGroups(created.id);
    }

    $("#modal-equipment-form").close();
    await refreshAll();
  } catch (err) {
    showInline(errEl, err.message || "Could not save this gear.");
  } finally {
    btn.disabled = false;
    btn.textContent = "Save";
  }
}

async function handleDeleteEquipment(equipmentId) {
  const eq = getEquipmentById(equipmentId);
  if (!eq) return;
  if (!confirm(`Delete "${eq.name}" and all of its units & history? This cannot be undone.`)) return;

  const { error } = await supabase.from("equipment").delete().eq("id", equipmentId);
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast(`Deleted ${eq.name}.`, "success");
  await refreshAll();
}

function openUnitForm({ unitId = null, equipmentId = null }) {
  $("#form-unit").reset();
  showInline($("#unit-error"), "");

  if (unitId) {
    const u = getUnitById(unitId);
    if (!u) return;
    $("#unit-form-title").textContent = `Edit Unit ${u.unit_label}`;
    $("#unit-id").value = u.id;
    $("#unit-equipment-id").value = u.equipment_id;
    $("#unit-label").value = u.unit_label;
    $("#unit-serial").value = u.serial_number || "";
    $("#unit-status").value = u.status;
    $("#unit-status").disabled = u.status === "checked_out";
    $("#unit-condition").value = u.condition;
    $("#unit-notes").value = u.notes || "";
  } else {
    const existing = getUnitsByEquipment(equipmentId);
    $("#unit-form-title").textContent = "Add physical unit";
    $("#unit-id").value = "";
    $("#unit-equipment-id").value = equipmentId;
    $("#unit-label").value = `#${existing.length + 1}`;
    $("#unit-status").value = "available";
    $("#unit-status").disabled = false;
    $("#unit-condition").value = "good";
  }

  $("#modal-unit-form").showModal();
}

async function handleSaveUnit(e) {
  e.preventDefault();
  const errEl = $("#unit-error");
  const btn = $("#btn-save-unit");
  showInline(errEl, "");
  btn.disabled = true;

  try {
    const id = $("#unit-id").value;
    const payload = {
      unit_label: $("#unit-label").value.trim(),
      serial_number: $("#unit-serial").value.trim(),
      condition: $("#unit-condition").value,
      notes: $("#unit-notes").value.trim(),
    };
    if (!$("#unit-status").disabled) {
      payload.status = $("#unit-status").value;
    }

    if (id) {
      const { error } = await supabase.from("equipment_units").update(payload).eq("id", id);
      if (error) throw error;
      toast("Unit updated.", "success");
    } else {
      const { error } = await supabase.from("equipment_units").insert({
        ...payload,
        equipment_id: $("#unit-equipment-id").value,
      });
      if (error) throw error;
      toast("Unit added.", "success");
    }

    $("#modal-unit-form").close();
    await refreshAll();
  } catch (err) {
    showInline(errEl, err.message || "Could not save unit.");
  } finally {
    btn.disabled = false;
  }
}

async function handleToggleUnitRepair(unitId, nextStatus) {
  const u = getUnitById(unitId);
  if (!u || u.status === "checked_out") return;
  const payload = { status: nextStatus };
  if (nextStatus === "available" && u.condition === "damaged") {
    payload.condition = "good";
  }
  const { error } = await supabase
    .from("equipment_units")
    .update(payload)
    .eq("id", unitId);
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast(
    nextStatus === "available"
      ? `Unit ${u.unit_label} marked repaired & ready.`
      : `Unit ${u.unit_label} marked as needs repair.`,
    "success"
  );
  await refreshAll();
}

async function handleDeleteUnit(unitId) {
  const u = getUnitById(unitId);
  if (!u) return;
  if (!confirm(`Delete Unit ${u.unit_label}?`)) return;
  const { error } = await supabase.from("equipment_units").delete().eq("id", unitId);
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast(`Deleted Unit ${u.unit_label}.`, "success");
  await refreshAll();
}

async function handleAddRole(e) {
  e.preventDefault();
  const rawId = $("#role-email").value.trim();
  const email = normalizeAdminId(rawId);
  const role = $("#role-level").value;
  const password = $("#role-password").value;
  const notifyEmail = ($("#role-notify-email")?.value || "").trim().toLowerCase();
  const notifyOn = Boolean($("#role-notify-on")?.checked);
  const errEl = $("#role-form-error");
  showInline(errEl, "");

  if (password.length < 6) {
    showInline(errEl, "Password must be at least 6 characters.");
    return;
  }

  try {
    const { error } = await supabase.from("role_assignments").insert({
      email,
      role,
      added_by: state.user.email.toLowerCase(),
      notify_on_take: notifyOn,
      notification_email: notifyEmail,
    });
    if (error) throw error;

    const { error: pwErr } = await supabase.rpc("admin_set_member_password", {
      p_identifier: email,
      p_password: password,
    });
    if (pwErr) throw pwErr;

    toast(`Added ${displayAdminId(email)} as ${ROLE_LABELS[role]} with password.`, "success");
    await refreshAll();
  } catch (err) {
    showInline(errEl, err.message || "Could not assign role.");
  }
}

async function handleToggleNotify(email, nextVal) {
  const row = state.roles.find((r) => r.email === email);
  const hasRealEmail =
    (row?.notification_email || "").includes("@") || !email.endsWith(`@${ID_DOMAIN}`);
  if (nextVal && !hasRealEmail) {
    const entered = prompt(`Enter the Gmail address to send alerts for ${displayAdminId(email)}:`);
    if (!entered || !entered.includes("@")) {
      toast("Valid email address required to turn on alerts.", "error");
      return;
    }
    const { error } = await supabase
      .from("role_assignments")
      .update({ notify_on_take: true, notification_email: entered.trim().toLowerCase() })
      .eq("email", email);
    if (error) {
      toast(error.message, "error");
      return;
    }
    toast(`Alerts enabled for ${entered.trim().toLowerCase()}.`, "success");
    await refreshAll();
    return;
  }

  const { error } = await supabase
    .from("role_assignments")
    .update({ notify_on_take: nextVal })
    .eq("email", email);
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast(`Take alerts ${nextVal ? "ON" : "OFF"} for ${displayAdminId(email)}.`, "success");
  await refreshAll();
}

async function handleEditNotifyEmail(email, currentEmail) {
  const entered = prompt(
    `Alert email for ${displayAdminId(email)} (leave blank to use their login Gmail):`,
    currentEmail || ""
  );
  if (entered === null) return;
  const clean = entered.trim().toLowerCase();
  if (clean && !clean.includes("@")) {
    toast("Please enter a valid email address.", "error");
    return;
  }
  const { error } = await supabase
    .from("role_assignments")
    .update({ notification_email: clean })
    .eq("email", email);
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast("Alert email updated.", "success");
  await refreshAll();
}

async function handleToggleRole(email, nextRole) {
  const { error } = await supabase
    .from("role_assignments")
    .update({ role: nextRole })
    .eq("email", email);
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast(`Updated ${email} to ${ROLE_LABELS[nextRole]}.`, "success");
  await refreshAll();
}

async function handleRemoveRole(email) {
  if (!confirm(`Remove admin/manager role from ${email}?`)) return;
  const { error } = await supabase.from("role_assignments").delete().eq("email", email);
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast(`Removed role from ${email}.`, "success");
  await refreshAll();
}

function openEditRecordModal(checkoutId) {
  const rec = getCheckoutById(checkoutId);
  if (!rec) return;
  $("#rec-id").value = rec.id;
  $("#rec-name").value = rec.borrower_name;
  $("#rec-purpose").value = rec.purpose || "";
  $("#rec-co-notes").value = rec.checkout_notes || "";
  $("#rec-ret-notes").value = rec.return_notes || "";
  showInline($("#rec-error"), "");
  $("#modal-edit-record").showModal();
}

async function handleSaveRecord(e) {
  e.preventDefault();
  const errEl = $("#rec-error");
  showInline(errEl, "");

  try {
    const { error } = await supabase
      .from("checkouts")
      .update({
        borrower_name: $("#rec-name").value.trim(),
        purpose: $("#rec-purpose").value.trim(),
        checkout_notes: $("#rec-co-notes").value.trim(),
        return_notes: $("#rec-ret-notes").value.trim(),
      })
      .eq("id", $("#rec-id").value);
    if (error) throw error;
    $("#modal-edit-record").close();
    toast("Checkout record updated.", "success");
    await refreshAll();
  } catch (err) {
    showInline(errEl, err.message || "Could not update record.");
  }
}

async function handleDeleteRecord(checkoutId) {
  if (!confirm("Delete this checkout record permanently?")) return;
  const { error } = await supabase.from("checkouts").delete().eq("id", checkoutId);
  if (error) {
    toast(error.message, "error");
    return;
  }
  toast("Record deleted.", "success");
  await refreshAll();
}

// ---------- Enrolment video (Add/Edit gear): the AI learns what the item looks like ----------
const enrol = { file: null };

async function authHeader() {
  const { data } = await supabase.auth.getSession();
  return data?.session?.access_token ? { Authorization: `Bearer ${data.session.access_token}` } : {};
}

function setEnrolFile(file) {
  enrol.file = file || null;
  $("#eq-video-chip").hidden = !file;
  $("#eq-video-name").textContent = file ? `${file.name || "video"} · ${(file.size / 1048576).toFixed(1)} MB` : "";
}

async function resetEnrolVideo(equipmentId) {
  setEnrolFile(null);
  const field = $("#eq-video-field");
  const api = recognitionUrl();
  field.hidden = !api;
  $("#eq-video-status").textContent = "";
  if (!api || !equipmentId) return;
  try {
    const counts = await (await fetch(`${api}/enroll`)).json();
    const c = counts[equipmentId] || {};
    $("#eq-video-status").textContent = c.video
      ? `${c.video} views saved from video. Record again to replace them.`
      : "No video yet. Without one the AI only knows the gear photo.";
  } catch {
    /* status is a nicety; ignore */
  }
}

// Keep the screen on while a video is read and sent: a locked phone pauses the page, and the work stops.
async function keepAwake() {
  try {
    return (await navigator.wakeLock?.request("screen")) || null;
  } catch {
    return null; // not supported or refused (battery saver): the steps below still cope with a locked screen
  }
}

// fetch() can't report upload progress; XMLHttpRequest can.
function postWithProgress(url, body, headers, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    for (const [k, v] of Object.entries(headers || {})) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.upload.onload = () => onProgress(1);
    xhr.onload = () => {
      let json = {};
      try {
        json = JSON.parse(xhr.responseText);
      } catch {
        /* not JSON */
      }
      resolve({ ok: xhr.status >= 200 && xhr.status < 300, status: xhr.status, json });
    };
    xhr.onerror = () => reject(new Error("The upload was interrupted. Check the connection and try again."));
    xhr.send(body);
  });
}

async function submitEnrolVideo(equipmentId, btn) {
  const api = recognitionUrl();
  if (!api || !enrol.file) return;
  const label = btn.textContent;
  let lock = await keepAwake();
  const relock = async () => {
    if (!document.hidden && lock?.released !== false) lock = await keepAwake(); // the lock ends when the screen goes off
  };
  document.addEventListener("visibilitychange", relock);
  try {
    // Normal path: this phone picks ~20 good frames and uploads only those (about 1 to 2 MB).
    // If the phone can't read the video, the whole file is uploaded and the server does it.
    let picked = null;
    btn.textContent = "Reading video…";
    try {
      picked = await extractFrames(enrol.file, { onProgress: (p) => (btn.textContent = `Reading video… ${Math.round(p * 100)}%`) });
    } catch (err) {
      if (err instanceof BadVideo) throw err;
      picked = null;
    }
    const fd = new FormData();
    fd.append("mode", "replace");
    let url = `${api}/enroll/${equipmentId}`;
    if (picked) {
      picked.blobs.forEach((b, i) => fd.append("frames", b, `f${i}.jpg`));
      url += "/frames";
    } else {
      fd.append("video", enrol.file, enrol.file.name || "video.mp4");
    }
    const what = picked ? "Sending frames" : "Uploading video";
    btn.textContent = `${what}…`;
    const res = await postWithProgress(url, fd, await authHeader(), (p) => {
      btn.textContent = p < 1 ? `${what}… ${Math.round(p * 100)}%` : "Teaching the AI…";
    });
    const body = res.json;
    if (!res.ok) throw new Error(body.detail || `Upload failed (${res.status})`);
    const warn = [...(picked?.warnings || []), ...(body.warnings || [])][0];
    toast(`AI learned ${body.views_saved} views of this gear.${warn ? " " + warn : ""}`, warn ? "info" : "success");
  } catch (err) {
    // The gear itself is saved; only the video step failed.
    toast(`Gear saved, but the video was not used: ${err.message}`, "error");
  } finally {
    btn.textContent = label;
    document.removeEventListener("visibilitychange", relock);
    lock?.release?.().catch(() => {});
  }
  setEnrolFile(null);
}

// "Same as" – gear that is interchangeable (two copies of one lens): a scan treats them as one thing.
async function loadSameList(equipmentId) {
  const api = recognitionUrl();
  const field = $("#eq-same-field");
  const list = $("#eq-same-list");
  field.hidden = !api;
  list.innerHTML = "";
  if (!api) return;
  let mine = [];
  try {
    mine = (await (await fetch(`${api}/groups`)).json())[equipmentId] || [];
  } catch {
    /* none yet */
  }
  const others = state.equipment.filter((e) => e.id !== equipmentId).sort((a, b) => a.name.localeCompare(b.name));
  list.innerHTML = others
    .map((e) => `<label class="same-opt"><input type="checkbox" value="${e.id}" ${mine.includes(e.id) ? "checked" : ""}> ${esc(e.name)}</label>`)
    .join("");
  list.dataset.initial = JSON.stringify(mine.sort());
}

async function submitGroups(equipmentId) {
  const api = recognitionUrl();
  const list = $("#eq-same-list");
  if (!api || list.hidden === undefined) return;
  const picked = [...list.querySelectorAll("input:checked")].map((i) => i.value).sort();
  if (JSON.stringify(picked) === (list.dataset.initial || "[]")) return;
  try {
    const res = await fetch(`${api}/groups/${equipmentId}`, {
      method: "POST",
      headers: { "content-type": "application/json", ...(await authHeader()) },
      body: JSON.stringify({ same_as: picked }),
    });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Failed (${res.status})`);
  } catch (err) {
    toast(`Gear saved, but "same as" was not saved: ${err.message}`, "error");
  }
}

function initEnrolVideo() {
  $("#eq-video-record").addEventListener("click", () => $("#eq-video-cam").click());
  $("#eq-video-pick").addEventListener("click", () => $("#eq-video-file").click());
  for (const id of ["#eq-video-cam", "#eq-video-file"]) {
    $(id).addEventListener("change", (e) => {
      setEnrolFile(e.target.files?.[0] || null);
      e.target.value = "";
    });
  }
  $("#eq-video-clear").addEventListener("click", () => setEnrolFile(null));
}

// ---------- AI scan (photo -> suggested catalogue items -> existing Take flow) ----------
// The recognition service only ever suggests rows that already exist in the catalogue. Nothing is
// taken until the person confirms here AND completes the normal Take form (photo, name, Face ID).
function recognitionUrl() {
  if (RECOGNITION_API_URL) return RECOGNITION_API_URL.replace(/\/$/, "");
  // Dev convenience: ?scan_api=http://192.168.1.5:8000 on localhost / a private network address only.
  const host = location.hostname;
  const isDev = host === "localhost" || /^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host);
  if (!isDev) return "";
  const fromQuery = new URLSearchParams(location.search).get("scan_api");
  try {
    if (fromQuery) localStorage.setItem("shelfie_scan_api", fromQuery);
    return (localStorage.getItem("shelfie_scan_api") || "").replace(/\/$/, "");
  } catch {
    return "";
  }
}

const scan = {
  mode: "single",
  blob: null,
  previewUrl: "",
  rows: [], // editable suggestions
  busy: false,
  error: "",
  hint: "", // photo-quality advice shown before anything is uploaded
  pendingFile: null,
  seen: { file: null, ids: new Set() }, // the scan photo being used for a Take or Return, and the gear the AI itself recognised in it
  nextKey: 1,
};

function readyUnitsOf(equipmentId, alsoIds = []) {
  const ids = new Set([equipmentId, ...alsoIds]);
  return state.units
    .filter((u) => ids.has(u.equipment_id) && canTakeNow(u))
    .sort((a, b) => String(a.unit_label).localeCompare(String(b.unit_label), undefined, { numeric: true }));
}

function scanRowFromPrediction(p) {
  const eq = p.item ? getEquipmentById(p.item.id) : null; // a stale id (gear since deleted) is treated as not recognised
  const known = (a) => (a?.item && getEquipmentById(a.item.id) ? a.item.id : null);
  return {
    key: scan.nextKey++,
    itemId: eq ? eq.id : null,
    quantity: Math.max(1, p.quantity || 1),
    status: eq ? p.status : "unrecognised",
    confidence: p.confidence || 0,
    alternatives: (p.alternatives || []).map(known).filter(Boolean),
    groupIds: eq ? (p.group_ids?.length ? p.group_ids.filter((id) => getEquipmentById(id)) : [eq.id]) : [],
    original: eq ? { itemId: eq.id, quantity: Math.max(1, p.quantity || 1), status: p.status } : null,
    manual: false,
  };
}

function openScanModal() {
  scan.rows = [];
  scan.blob = null;
  scan.file = null;
  scan.error = "";
  scan.hint = "";
  scan.pendingFile = null;
  scan.busy = false;
  if (scan.previewUrl) URL.revokeObjectURL(scan.previewUrl);
  scan.previewUrl = "";
  renderScan();
  $("#modal-scan-mode").close();
  if (!$("#modal-scan").open) $("#modal-scan").showModal();
}

// The Scan button: a small popup asks for one item or several.
function chooseScanMode() {
  $("#modal-scan").close();
  $("#modal-scan-mode").showModal();
}

function startScan(mode) {
  scan.mode = mode;
  // Laptops show the camera inside the scan window. Phones open their own camera on top of the popup,
  // so backing out of it lands on the popup again; the scan window opens once there is a photo.
  if (isLaptop()) openScanModal();
  openCamera("scan");
}

function cancelScanCamera() {
  const nothingYet = !scan.blob && !scan.hint && !scan.error && !scan.busy;
  if (nothingYet) chooseScanMode();
}

function equipmentOptions(selectedId, preferredIds = []) {
  const opt = (eq) => `<option value="${esc(eq.id)}" ${eq.id === selectedId ? "selected" : ""}>${esc(eq.name)}</option>`;
  const pref = preferredIds.map(getEquipmentById).filter(Boolean);
  const rest = state.equipment.filter((e) => !preferredIds.includes(e.id));
  return `
    <option value="" ${selectedId ? "" : "selected"} disabled>Choose the right one…</option>
    ${pref.length ? `<optgroup label="Best guesses">${pref.map(opt).join("")}</optgroup>` : ""}
    <optgroup label="All gear">${rest.map(opt).join("")}</optgroup>`;
}

function scanRowHtml(row) {
  const eq = row.itemId ? getEquipmentById(row.itemId) : null;
  const ready = eq ? readyUnitsOf(eq.id, row.groupIds || []).length : 0;
  const badge = !eq
    ? `<span class="status-badge maintenance">Pick one</span>`
    : row.chosen
      ? `<span class="status-badge available">Your choice</span>`
      : row.status === "matched" && !row.reviewing
      ? `<span class="status-badge available">Matched</span>`
      : `<span class="status-badge partial">Check this</span>`;
  const needsChoice = !eq || row.status !== "matched" || row.reviewing;
  const out = eq ? state.units.filter((u) => [eq.id, ...(row.groupIds || [])].includes(u.equipment_id) && getCheckoutById(u.active_checkout_id)).length : 0;
  const warn = !eq || row.quantity <= ready
    ? ""
    : !ready && out
      ? `<span class="field-hint">Taken out right now, so you can return it.</span>`
      : `<span class="scan-warn">Only ${ready} ready${ready ? "" : " (all taken or in repair)"}.</span>`;

  return `
    <div class="scan-row ${eq ? "" : "needs-choice"}" data-scan-row="${row.key}">
      <div class="scan-thumb">${eq?.photo_url ? `<img src="${esc(smallPhoto(eq.photo_url))}" alt="">` : `<span>?</span>`}</div>
      <div class="scan-main">
        <div class="scan-title">
          <strong>${eq ? esc(eq.name) : "Not recognised"}</strong>
          ${badge}
        </div>
        <span class="field-hint">${eq ? `${esc(eq.category)} · ${ready} ready` : "Choose from the list, or remove this row."}${row.confidence && eq ? ` · ${Math.round(row.confidence * 100)}% sure` : ""}</span>
        ${needsChoice ? `<select class="scan-select" data-scan-pick="${row.key}" aria-label="Which gear is this?">${equipmentOptions(row.itemId, row.alternatives)}</select>` : `<button class="link-btn" type="button" data-scan-wrong="${row.key}">Not right?</button>`}
        ${warn}
      </div>
      <div class="scan-side">
        <div class="stepper" role="group" aria-label="Quantity">
          <button type="button" data-scan-qty="${row.key}" data-delta="-1" aria-label="Fewer">−</button>
          <span>${row.quantity}</span>
          <button type="button" data-scan-qty="${row.key}" data-delta="1" aria-label="More">+</button>
        </div>
        <button class="link-btn danger-link" type="button" data-scan-remove="${row.key}">Remove</button>
      </div>
    </div>`;
}

function renderScan() {
  const body = $("#scan-body");
  $("#scan-title").textContent = scan.mode === "multi" ? "Scan multiple" : "Scan single";

  let main = "";
  if (scan.busy) {
    main = `<div class="scan-busy"><span class="spinner" aria-hidden="true"></span><p>Looking at your photo…</p><span class="field-hint">${scan.mode === "multi" ? "Photos with several items take a little longer." : "This takes a couple of seconds."}</span></div>`;
  } else if (scan.hint) {
    main = `
      <div class="scan-hint"><strong>Better photo, better match</strong><p>${esc(scan.hint)}</p></div>
      <div class="scan-actions">
        <button class="button primary" type="button" data-scan-retake>Retake</button>
        <button class="button ghost" type="button" data-scan-anyway>Scan this one anyway</button>
      </div>`;
  } else if (!scan.blob) {
    main = `
      ${scan.error ? `<div class="inline-error">${esc(scan.error)}</div>` : `<p class="scan-help">${scan.mode === "single" ? "Photograph <strong>one</strong> piece of gear." : "Photograph <strong>several</strong> pieces together."}</p>`}
      <div class="scan-actions">
        <button class="button primary" type="button" data-scan-take>${icon("camera")}${scan.error ? "Try again" : "Take photo"}</button>
      </div>`;
  } else {
    const total = scan.rows.reduce((n, r) => n + (r.itemId ? r.quantity : 0), 0);
    const ready = unitsForScanRows().unitIds.length;
    // offer to return the gear if this person has it out, or if none is in the office to take
    const out = returnUnitsForScanRows();
    const back = out.mine || !ready ? out.unitIds.length : 0;
    const missing = back ? takenWith(out.unitIds) : [];
    // a leading guess that was not clearly matched must be explicitly picked by the person
    const unresolved = scan.rows.filter((r) => !r.itemId || (r.status !== "matched" && !r.chosen)).length;
    main = `
      <div class="scan-preview"><img src="${esc(scan.previewUrl)}" alt="Your photo"></div>
      ${scan.error ? `<div class="inline-error">${esc(scan.error)}</div>` : ""}
      ${
        scan.rows.length
          ? `<h3 class="scan-h">Confirm what's in the photo</h3>
             <div class="scan-rows">${scan.rows.map(scanRowHtml).join("")}</div>`
          : `<div class="empty-state"><h3>Nothing recognised</h3><p>Try a closer, well-lit photo, or add the gear by hand below.</p></div>`
      }
      ${
        missing.length
          ? `<div class="scan-missing">
               <strong>Taken with it, not in your photo: ${esc(countedNames(missing))}</strong>
               <span>Returning ${missing.length === 1 ? "it" : "them"} too? Put everything in one picture and scan again.</span>
               <button class="button secondary sm" type="button" data-scan-all>${icon("camera")}Scan everything together</button>
             </div>`
          : ""
      }
      <button class="button secondary sm" type="button" data-scan-add>+ Add gear by hand</button>
      <p class="field-hint scan-privacy">If you correct a result, the photo and your correction are saved to improve recognition.</p>
      <div class="scan-footer">
        <button class="button ghost" type="button" data-scan-again>Scan again</button>
        ${ready ? `<button class="button secondary" type="button" data-scan-select ${!unresolved ? "" : "disabled"}>Add to selection</button>` : ""}
        ${back ? `<button class="button ${ready ? "secondary" : "primary"}" type="button" data-scan-return ${!unresolved ? "" : "disabled"}>Return ${back} item${back === 1 ? "" : "s"}</button>` : ""}
        ${ready || !back ? `<button class="button primary" type="button" data-scan-confirm ${total && ready && !unresolved ? "" : "disabled"}>${takeWord()} ${ready || ""} item${ready === 1 ? "" : "s"}</button>` : ""}
      </div>
      ${unresolved ? `<span class="field-hint">Choose or remove the highlighted rows to continue.</span>` : ""}`;
  }

  body.innerHTML = main;
}

async function runScan(file, force = false) {
  scan.busy = true;
  scan.error = "";
  scan.hint = "";
  scan.pendingFile = null;
  scan.rows = [];
  renderScan();
  try {
    const blob = await compressImageFile(file, 1000);
    if (!force) {
      const advice = await imageQuality(blob); // cheap check on the phone: don't upload a photo we know is poor
      if (advice) {
        scan.hint = advice;
        scan.pendingFile = file;
        return;
      }
    }
    scan.blob = blob;
    scan.file = file; // full-size original: becomes the condition photo if they take or return the gear
    if (scan.previewUrl) URL.revokeObjectURL(scan.previewUrl);
    scan.previewUrl = URL.createObjectURL(blob);

    const form = new FormData();
    form.append("image", blob, "scan.jpg");
    form.append("mode", scan.mode);
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 90000);
    let res;
    try {
      res = await fetch(`${recognitionUrl()}/scan`, { method: "POST", body: form, signal: ctrl.signal });
    } finally {
      clearTimeout(timer);
    }
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}));
      throw new Error(detail.detail || `Scanner returned an error (${res.status}).`);
    }
    const data = await res.json();
    scan.rows = (data.predictions || []).map(scanRowFromPrediction);
    scan.predictedSnapshot = scan.rows.map((r) => ({ id: r.itemId, quantity: r.quantity, status: r.status, confidence: r.confidence }));
  } catch (err) {
    scan.blob = null;
    scan.error =
      err.name === "AbortError"
        ? "The scan took too long. Try again."
        : err instanceof TypeError
          ? "Can't reach the scanner right now. You can still pick gear by hand."
          : err.message;
  } finally {
    scan.busy = false;
    renderScan();
  }
}

function scanCorrections() {
  const final = scan.rows.filter((r) => r.itemId).map((r) => ({ equipment_id: r.itemId, name: getEquipmentById(r.itemId)?.name, quantity: r.quantity }));
  const predicted = (scan.predictedSnapshot || []).filter((p) => p.id).map((p) => ({ equipment_id: p.id, name: getEquipmentById(p.id)?.name, quantity: p.quantity, status: p.status, confidence: p.confidence }));
  const sig = (list) => list.map((x) => `${x.equipment_id}:${x.quantity}`).sort().join("|");
  const corrected = sig(final) !== sig(predicted) || scan.rows.some((r) => r.manual || r.reviewing) || (scan.predictedSnapshot || []).some((p) => p.status !== "matched");
  return { corrected, final, predicted };
}

function sendScanFeedback() {
  const { corrected, final, predicted } = scanCorrections();
  if (!corrected || !scan.blob) return;
  const form = new FormData();
  form.append("image", scan.blob, "scan.jpg");
  form.append("data", JSON.stringify({ mode: scan.mode, predicted, confirmed: final, app_version: "web" }));
  fetch(`${recognitionUrl()}/feedback`, { method: "POST", body: form }).catch(() => {});
}

// Turn confirmed rows into concrete unit ids using the live stock the page already has.
function unitsForScanRows() {
  const picked = [];
  const short = [];
  for (const r of scan.rows) {
    if (!r.itemId) continue;
    const ready = readyUnitsOf(r.itemId, r.groupIds || []).filter((u) => !picked.includes(u.id));
    picked.push(...ready.slice(0, r.quantity).map((u) => u.id));
    if (ready.length < r.quantity) short.push(`${getEquipmentById(r.itemId)?.name} (${ready.length} of ${r.quantity} ready)`);
  }
  return { unitIds: picked, short };
}

// The name of whoever is using this phone, for "your gear" (lower case, "" if unknown).
function myName() {
  return String(state.profile?.full_name || me.name || loadPasskey()?.name || loadSavedStaff().name || "").trim().toLowerCase();
}

// Units still out that were taken in the same Take as these (same person, same photo), apart from these.
// A multi-item Take saves one photo for all its items, which is what ties them together.
function takenWith(unitIds) {
  const key = (c) => (c?.checkout_photo_url ? `${c.borrower_name}\n${c.checkout_photo_url}` : "");
  const keys = new Set(unitIds.map((id) => key(getCheckoutById(getUnitById(id)?.active_checkout_id))).filter(Boolean));
  return state.units.filter((u) => !unitIds.includes(u.id) && keys.has(key(getCheckoutById(u.active_checkout_id))));
}

// "Battery ×2, Top handle"
function countedNames(units) {
  const counts = new Map();
  units.forEach((u) => {
    const name = getEquipmentById(u.equipment_id)?.name || "Item";
    counts.set(name, (counts.get(name) || 0) + 1);
  });
  return [...counts].map(([name, n]) => (n > 1 ? `${name} ×${n}` : name)).join(", ");
}

// Units of the scanned gear that are out, to return: the person's own first, then the longest out.
// Identical units are interchangeable, so the scan never needs to tell #1 from #2.
function returnUnitsForScanRows() {
  const mine = myName();
  const picked = [];
  let mineCount = 0;
  for (const r of scan.rows) {
    if (!r.itemId) continue;
    const ids = new Set([r.itemId, ...(r.groupIds || [])]);
    const out = state.units
      .map((u) => ({ u, co: getCheckoutById(u.active_checkout_id) }))
      .filter(({ u, co }) => co && ids.has(u.equipment_id) && !picked.includes(u.id))
      .sort((a, b) => {
        const am = mine && a.co.borrower_name.trim().toLowerCase() === mine ? 0 : 1;
        const bm = mine && b.co.borrower_name.trim().toLowerCase() === mine ? 0 : 1;
        return am - bm || String(a.co.checked_out_at).localeCompare(String(b.co.checked_out_at));
      });
    const chosen = out.slice(0, r.quantity);
    picked.push(...chosen.map(({ u }) => u.id));
    mineCount += chosen.filter(({ co }) => mine && co.borrower_name.trim().toLowerCase() === mine).length;
  }
  return { unitIds: picked, mine: mineCount };
}

// Gear a person picked or changed by hand is left out: that still has to be checked in the photo.
function rememberSeen() {
  const sure = scan.rows.filter((r) => r.original?.status === "matched" && r.itemId === r.original.itemId && !r.chosen && !r.manual);
  scan.seen = { file: scan.file, ids: new Set(sure.flatMap((r) => [r.itemId, ...(r.groupIds || [])])) };
}

function confirmScan(action) {
  rememberSeen();
  if (action === "return") {
    const { unitIds } = returnUnitsForScanRows();
    if (!unitIds.length) return;
    sendScanFeedback();
    $("#modal-scan").close();
    openReturnModal(unitIds, scan.file ? [scan.file] : []);
    return;
  }
  const { unitIds, short } = unitsForScanRows();
  if (unitIds.length === 0) {
    toast("None of these are ready to take right now.", "error");
    return;
  }
  sendScanFeedback();
  $("#modal-scan").close();
  if (short.length) toast(`Not enough ready: ${short.join(", ")}.`, "info");
  if (action === "take") {
    openCheckoutModal(unitIds, scan.file ? [scan.file] : []); // the normal Take form, with the scan photo as the condition photo
  } else {
    unitIds.forEach((id) => state.selected.add(id));
    renderCatalog();
    renderSelectBar();
    toast(`${unitIds.length} item${unitIds.length === 1 ? "" : "s"} selected. Tap Take or Book.`, "success");
  }
}

// Mobile: tables are shown as cards, so every cell needs its column name (CSS prints it via data-label).
function labelTableCells() {
  document.querySelectorAll(".table-wrap table").forEach((t) => {
    const heads = [...t.querySelectorAll("thead th")].map((th) => th.textContent.trim());
    t.querySelectorAll("tbody tr").forEach((tr) => {
      [...tr.children].forEach((td, i) => {
        if (heads[i] && td.dataset.label !== heads[i]) td.dataset.label = heads[i];
      });
    });
  });
}
function applyBranding() {
  document.title = BRAND_NAME;
  $("#brand-name").textContent = BRAND_NAME;
  $("#footer-brand").textContent = BRAND_NAME;
  const logo = $("#brand-logo");
  logo.src = BRAND_LOGO;
  logo.onerror = () => (logo.hidden = true);
  $("#brand-home").setAttribute("aria-label", `${BRAND_NAME} home`);
}

function initTableLabels() {
  let queued = false;
  new MutationObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      labelTableCells();
    });
  }).observe(document.body, { childList: true, subtree: true });
}

function initScan() {
  if (!recognitionUrl()) return; // feature off until a recognition service is configured
  $("#btn-scan").hidden = false;
  $("#btn-scan").addEventListener("click", chooseScanMode);
  $("#modal-scan-mode").addEventListener("click", (e) => {
    const pick = e.target.closest("[data-scan-start]");
    if (pick) startScan(pick.dataset.scanStart);
  });

  $("#scan-photo-capture").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (!$("#modal-scan").open) openScanModal();
    runScan(file);
  });

  const body = $("#scan-body");
  body.addEventListener("click", (e) => {
    const t = (sel) => e.target.closest(sel);
    let el;
    if (t("[data-scan-take]") || t("[data-scan-retake]")) {
      openCamera("scan"); // webcam view on laptops, the phone's own camera otherwise
    } else if ((el = t("[data-scan-wrong]"))) {
      const row = scan.rows.find((r) => r.key === Number(el.dataset.scanWrong));
      if (row) row.reviewing = true;
      renderScan();
    } else if ((el = t("[data-scan-qty]"))) {
      const row = scan.rows.find((r) => r.key === Number(el.dataset.scanQty));
      if (row) row.quantity = Math.max(1, Math.min(50, row.quantity + Number(el.dataset.delta)));
      renderScan();
    } else if ((el = t("[data-scan-remove]"))) {
      scan.rows = scan.rows.filter((r) => r.key !== Number(el.dataset.scanRemove));
      renderScan();
    } else if (t("[data-scan-add]")) {
      scan.rows.push({ key: scan.nextKey++, itemId: null, quantity: 1, status: "unrecognised", confidence: 0, alternatives: [], original: null, manual: true });
      renderScan();
    } else if (t("[data-scan-anyway]")) {
      if (scan.pendingFile) runScan(scan.pendingFile, true);
    } else if (t("[data-scan-all]")) {
      startScan("multi"); // several items in one photo
    } else if (t("[data-scan-again]")) {
      chooseScanMode();
    } else if (t("[data-scan-confirm]")) {
      confirmScan("take");
    } else if (t("[data-scan-return]")) {
      confirmScan("return");
    } else if (t("[data-scan-select]")) {
      confirmScan("select");
    }
  });
  body.addEventListener("change", (e) => {
    const sel = e.target.closest("[data-scan-pick]");
    if (!sel) return;
    const row = scan.rows.find((r) => r.key === Number(sel.dataset.scanPick));
    if (!row) return;
    row.itemId = sel.value;
    row.groupIds = [];
    row.status = "matched";
    row.reviewing = true; // keep the dropdown visible so it stays changeable
    row.chosen = true;
    row.manual = row.manual || !row.original || row.original.itemId !== sel.value;
    renderScan();
  });
}

// ---------- Date-time fields ----------
// iOS Safari draws a bare datetime-local oddly (wide, centred, can overflow). The real input stays
// on top, invisible, so a tap still opens the native picker; a plain text box shows the value.
function formatDtDisplay(value) {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function syncDtDisplay(input) {
  const text = input.parentElement?.querySelector(".dt-text");
  if (!text) return;
  const shown = formatDtDisplay(input.value);
  text.textContent = shown || "Tap to choose";
  text.classList.toggle("is-empty", !shown);
}

function syncAllDtDisplays() {
  $$(".dt-wrap input").forEach(syncDtDisplay);
}

function enhanceDatetimeInputs() {
  $$('input[type="datetime-local"]').forEach((input) => {
    if (input.parentElement.classList.contains("dt-wrap")) return;
    const wrap = document.createElement("div");
    wrap.className = "dt-wrap";
    input.before(wrap);
    wrap.innerHTML = `<div class="dt-display" aria-hidden="true"><span class="dt-text"></span>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M8 3v4M16 3v4M3 10h18"/></svg></div>`;
    wrap.appendChild(input);
    input.addEventListener("input", () => syncDtDisplay(input));
    input.addEventListener("change", () => syncDtDisplay(input));
    input.form?.addEventListener("reset", () => setTimeout(() => syncDtDisplay(input), 0));
    syncDtDisplay(input);
  });
}

// ---------- Event Wiring ----------
function initEvents() {
  enhanceDatetimeInputs();
  initScan();
  initEnrolVideo();
  initTableLabels();
  applyBranding();
  // Tabs
  $$(".nav-tab").forEach((btn) =>
    btn.addEventListener("click", () => switchView(btn.dataset.view))
  );
  $("#brand-home").addEventListener("click", (e) => {
    e.preventDefault();
    switchView("catalog");
  });
  $$("[data-admin-tab]").forEach((btn) =>
    btn.addEventListener("click", () => switchAdminTab(btn.dataset.adminTab))
  );

  // Filters
  $("#search-input").addEventListener("input", (e) => {
    state.search = e.target.value;
    renderCatalog();
  });
  $("#category-filters").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-cat]");
    if (!btn) return;
    state.category = btn.dataset.cat;
    renderCatalog();
  });
  $("#history-search").addEventListener("input", (e) => {
    state.historySearch = e.target.value;
    renderHistoryView();
  });

  // Auth triggers & forms (ID + Password)
  $("#form-auth-login").addEventListener("submit", handlePasswordLogin);
  $("#form-set-password").addEventListener("submit", handleSavePassword);
  $("#btn-alert-late").addEventListener("click", toggleLateAlerts);
  $("#btn-change-my-pw").addEventListener("click", () => {
    if (state.user?.email) openPasswordModal(state.user.email.toLowerCase());
  });

  // Modals & forms
  $("#form-checkout").addEventListener("submit", handleCheckoutSubmit);
  $("#form-book").addEventListener("submit", handleBookSubmit);
  $("#btn-select-clear").addEventListener("click", () => {
    state.selected.clear();
    renderCatalog();
    renderSelectBar();
  });
  $("#btn-select-take").addEventListener("click", () => openCheckoutModal([...state.selected]));
  $("#btn-select-book").addEventListener("click", openBookModal);
  document.addEventListener("change", (e) => {
    const cb = e.target.closest?.("[data-select-unit]");
    if (!cb) return;
    const id = cb.dataset.selectUnit;
    if (cb.checked) state.selected.add(id);
    else state.selected.delete(id);
    cb.closest(".unit-action-row")?.classList.toggle("is-selected", cb.checked);
    renderSelectBar();
  });
  document.addEventListener("click", (e) => {
    const c = e.target.closest?.("[data-cancel-booking]");
    if (c) handleCancelBooking(c.dataset.cancelBooking);
  });
  $("#form-return").addEventListener("submit", handleReturnSubmit);
  $("#ret-before-summary").addEventListener("change", (e) => {
    const sel = e.target.closest("[data-ret-swap]");
    if (!sel) return;
    returnQueue[Number(sel.dataset.retSwap)] = sel.value;
    renderReturnSummary();
  });
  $("#form-equipment").addEventListener("submit", handleSaveEquipment);
  $("#form-unit").addEventListener("submit", handleSaveUnit);
  $("#form-record").addEventListener("submit", handleSaveRecord);
  $("#btn-add-equipment").addEventListener("click", () => openEquipmentForm(null));

  $$("[data-identify]").forEach((b) => b.addEventListener("click", () => identify(b.dataset.identify)));
  $$("[data-identity-switch]").forEach((b) =>
    b.addEventListener("click", () => switchIdentity(b.dataset.identitySwitch))
  );

  bindPhotoWidget("co");
  bindPhotoWidget("ret");
  bindPhotoWidget("eq");

  // Close modal buttons & backdrop click
  document.addEventListener("click", (e) => {
    const photoRemove = e.target.closest("[data-photo-remove]");
    if (photoRemove) {
      removePhoto(photoRemove.dataset.photoRemove, Number(photoRemove.dataset.photoIndex));
      return;
    }
    const camOpen = e.target.closest("[data-cam-open]");
    if (camOpen) {
      openCamera(camOpen.dataset.camOpen);
      return;
    }

    const fileOpen = e.target.closest("[data-file-open]");
    if (fileOpen) {
      $(`#${fileOpen.dataset.fileOpen}-photo`)?.click();
      return;
    }

    const camSnap = e.target.closest("[data-cam-snap]");
    if (camSnap) {
      snapCameraPhoto(camSnap.dataset.camSnap);
      return;
    }

    const camFlip = e.target.closest("[data-cam-flip]");
    if (camFlip) {
      const k = camFlip.dataset.camFlip;
      photoState[k].facingMode =
        photoState[k].facingMode === "environment" ? "user" : "environment";
      openCamera(k);
      return;
    }

    const camStop = e.target.closest("[data-cam-stop]");
    if (camStop) {
      stopCamera(camStop.dataset.camStop);
      if (camStop.dataset.camStop === "scan") cancelScanCamera();
      return;
    }

    if (e.target.closest("[data-close-modal]")) {
      e.target.closest("dialog")?.close();
      return;
    }

    const triggerAuth = e.target.closest("[data-trigger-auth]");
    if (triggerAuth) {
      openAuthModal();
      return;
    }

    const zoomBtn = e.target.closest("[data-zoom-src]");
    if (zoomBtn) {
      openLightbox(zoomBtn.dataset.zoomSrc, zoomBtn.dataset.zoomCaption || "");
      return;
    }

    const openCo = e.target.closest("[data-open-checkout]");
    if (openCo) {
      openCheckoutModal(openCo.dataset.openCheckout);
      return;
    }

    const openRet = e.target.closest("[data-open-return]");
    if (openRet) {
      openReturnModal(openRet.dataset.openReturn);
      return;
    }

    const editEq = e.target.closest("[data-edit-eq]");
    if (editEq) {
      openEquipmentForm(editEq.dataset.editEq);
      return;
    }

    const delEq = e.target.closest("[data-delete-eq]");
    if (delEq) {
      handleDeleteEquipment(delEq.dataset.deleteEq);
      return;
    }

    const addUnit = e.target.closest("[data-add-unit]");
    if (addUnit) {
      openUnitForm({ equipmentId: addUnit.dataset.addUnit });
      return;
    }

    const setUnitStatus = e.target.closest("[data-set-unit-status]");
    if (setUnitStatus) {
      handleToggleUnitRepair(
        setUnitStatus.dataset.setUnitStatus,
        setUnitStatus.dataset.nextStatus
      );
      return;
    }

    const editUnit = e.target.closest("[data-edit-unit]");
    if (editUnit) {
      openUnitForm({ unitId: editUnit.dataset.editUnit });
      return;
    }

    const delUnit = e.target.closest("[data-delete-unit]");
    if (delUnit) {
      handleDeleteUnit(delUnit.dataset.deleteUnit);
      return;
    }

    const toggleNotify = e.target.closest("[data-toggle-notify]");
    if (toggleNotify) {
      handleToggleNotify(
        toggleNotify.dataset.toggleNotify,
        toggleNotify.dataset.nextNotify === "true"
      );
      return;
    }

    const editNotifyEmail = e.target.closest("[data-edit-notify-email]");
    if (editNotifyEmail) {
      handleEditNotifyEmail(
        editNotifyEmail.dataset.editNotifyEmail,
        editNotifyEmail.dataset.currentNotifyEmail
      );
      return;
    }

    const resetPw = e.target.closest("[data-reset-pw]");
    if (resetPw) {
      openPasswordModal(resetPw.dataset.resetPw);
      return;
    }

    const toggleRole = e.target.closest("[data-toggle-role]");
    if (toggleRole) {
      handleToggleRole(toggleRole.dataset.toggleRole, toggleRole.dataset.nextRole);
      return;
    }

    const removeRole = e.target.closest("[data-remove-role]");
    if (removeRole) {
      handleRemoveRole(removeRole.dataset.removeRole);
      return;
    }

    const editRec = e.target.closest("[data-edit-record]");
    if (editRec) {
      openEditRecordModal(editRec.dataset.editRecord);
      return;
    }

    const delRec = e.target.closest("[data-delete-record]");
    if (delRec) {
      handleDeleteRecord(delRec.dataset.deleteRecord);
      return;
    }

    const eqCard = e.target.closest("[data-open-eq]");
    if (eqCard) {
      renderDetailModal(eqCard.dataset.openEq);
    }
  });

  // Keyboard support on equipment cards
  document.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      const card = e.target.closest?.("[data-open-eq]");
      if (card) {
        e.preventDefault();
        renderDetailModal(card.dataset.openEq);
      }
    }
  });

  // Click outside dialog backdrop closes it & stop any open webcam on close
  $$("dialog").forEach((dlg) => {
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg) dlg.close();
    });
    dlg.addEventListener("close", () => {
      if (!dlg.open) stopCamerasIn(dlg); // this event comes late: the window may already be open again with a new camera
    });
  });

  // React to auth changes (magic link redirect, sign-in, sign-out)
  supabase.auth.onAuthStateChange((_event, session) => {
    const prevId = state.user?.id || null;
    const nextId = session?.user?.id || null;
    if (prevId !== nextId) {
      refreshAll();
    }
  });
}

initEvents();
initApprovals();
initIdentity();
refreshAll().then(() => {
  openFromHash();
  startIdentity();
});
