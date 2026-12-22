# AI scan

Point a phone at gear, and Shelfie suggests which registered item it is. You confirm, then the normal Take form opens. It never guesses outside your catalogue and never checks anything out by itself.

It needs the AI option from the installer. If it isn't installed, the Scan button is hidden.

## Where it runs and what it needs

The AI runs **on your Shelfie server**, not in the cloud and not on phones. Photos never leave your machine.

| | |
|---|---|
| **Models** | OWL-ViT (finds the gear in every photo and video frame) and DINOv2-base (tells one piece of gear from another; `EMBED_MODEL` changes it) |
| **Download** | about 1.5 GB at install (PyTorch); the two models (about 1 GB together) download on the first scan |
| **Memory** | about 1 GB extra RAM while scanning; plan for 2 GB total free |
| **Speed** | about 1.5 to 2 s per photo on a laptop CPU (finding the gear, then matching it), 2 to 4 s on a small server. About 0.3 s with a GPU. Each photo is looked at once: taking five items with one photo does not take five times as long |
| **GPU** | Optional. With an NVIDIA card and its driver installed, the installer picks the GPU build of PyTorch (about 3 GB instead of under 1 GB) and the AI uses the card by itself; 4 GB of video memory is plenty. `/ai/health` shows what it runs on. `SHELFIE_GPU=off` at install, or `AI_DEVICE=cpu` in `shelfie.env`, keeps it on the CPU |
| **Disk** | about 4 GB for the packages and model caches |
| **Software** | Python 3.10+. `ffmpeg` is optional (backup for phones that can't read their own video). Linux x86-64 is the tested platform |
| **Turn it off** | `SHELFIE_AI=off` removes the Scan button and the extra downloads |

## What the phone does and what the server does

The phone does only light work, which even old phones handle: it checks that a photo isn't too dark or blurry **before** uploading it, and it turns an enrolment video into about 20 sharp, varied pictures itself, so only about 1 to 2 MB is uploaded instead of a whole video. The heavy image-matching model always runs on the server, so slow phones scan just as fast as new ones.

If a phone can't read its own video (rare, some old Androids), the whole video is uploaded and the server extracts the frames (this is where `ffmpeg` is used).

## How it works

1. **You teach it once.** When you add or edit gear, film a short video of yourself turning the item in your hand (see below). Your phone picks about 20 sharp frames. The server finds the item in each frame and cuts it out, so it remembers the gear, not your hand or the room. Each view is also kept turned four ways, because people photograph gear at any angle. What was around the item (chairs, bags, the floor) is kept too, as examples of what is *not* gear.
2. **Someone scans.** They tap **Scan**, choose **Single** or **Multiple**, and the camera opens. Shelfie finds each piece of gear in the photo and compares only that with what it remembers. Confident match: it says so. Unsure: it says "uncertain" and asks the person to pick. Never seen it: "not recognised". In a several-items photo each piece is counted once, and the floor, furniture and hands are left out.
3. **Take or return from the result.** The scan photo becomes the condition photo, so there's no second photo to take.
4. **Corrections help.** When someone fixes a wrong suggestion, the photo is saved to `selfhost/data/ai/feedback/` for you to review.

## Filming a good video (10 to 20 seconds)

- Hold the item in your hand so it fills about half the picture, in good light. The background and your hand don't matter, but keep other gear out of the shot.
- Turn it slowly: front, back, both sides, top, bottom.
- **Close-up of the label or model name.** This is what separates look-alikes.
- Hold steady. Blurry frames are thrown away, and the app warns you if too few good frames were found. A photo that is too dark or blurry gets a "retake" hint before anything is sent.
- Re-film (Edit gear → Record video) if scans keep missing it. The new video replaces the old one.

## Look-alikes

- **Two copies of the same thing** (two identical lenses): keep them as one item with two units, or tick **Same as other gear** in the form. A scan then says "24-70" and gives out whichever unit is free.
- **Different models that look alike** (a mark 1 and mark 2): keep them as separate items and film each one's label. Shelfie shows "uncertain" and asks the person to choose when it can't tell.
- **Gear that isn't in Shelfie**: something unlike your other gear comes back as "not recognised". Something that closely resembles an item you have (another black lens, another Sony body) can still be matched to that item, so add all look-alike gear.

## Be realistic

- On a test with 6 enrolled items and 21 real handheld photos (two black Sony bodies among them), single scans named the right item in 16 of 17 photos, several-items scans got 14 of 15 photos right, and photos without gear never passed the condition-photo check. The one miss was a camera shown from underneath, a side its video barely showed: film every side. Expect more "uncertain" answers on look-alike gear and small accessories.
- It is a helper, not an authority: the person always confirms.
- A first scan downloads the models once. Scans take about 1 to 4 seconds on an ordinary CPU.
- Recording video in the app needs HTTPS on iPhones: see [Phones and HTTPS](phones-and-https.md). Over plain HTTP use **Choose video** and pick a video from the camera roll.

## Switching the model

The default is DINOv2-base. On a test with real handheld photos it named the right gear far more often than DINOv2-small, and DINOv2-large was slower without being better. Set `EMBED_MODEL=facebook/dinov2-small` (about 3x faster, less accurate) or `facebook/dinov2-large` to change it.

Fingerprints from different models (or an older Shelfie that fingerprinted whole frames) can't be compared. The first start after a change keeps a copy of the old file next to it (for example `references.dinov2-base#cls.bak`) and starts with no fingerprints. Catalogue photos are picked up again automatically. The frames chosen from each enrolment video are kept in `selfhost/data/ai/frames/`, so those items are read again automatically too, on the first scan (which is slow that once). Only gear enrolled before frames were kept has to be filmed again.
