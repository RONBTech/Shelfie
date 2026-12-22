# Quick start

You need one computer that stays on (Linux or macOS; on Windows use Docker or WSL, see [Docker](docker.md)). Everyone else uses the app in their phone's browser.

## 1. Get the code

```bash
git clone https://github.com/RONBTech/shelfie.git
cd shelfie/selfhost
```

## 2. Run the installer

```bash
./install.sh
```

It checks your computer, then asks:

| Question | What to answer |
|---|---|
| Company or team name | Shown in the header and footer, for example `Acme Studio` |
| Port | Press Enter for `8000` |
| Install AI scan? | `y` if you want to scan gear from photos (about 1.5 GB download). You can add it later by running the installer again |
| Admin sign-in ID | Press Enter for `admin`, or type your own |
| Admin password | Type one (8 or more characters), or press Enter and one is generated and shown once |

Requirement it will tell you about if missing: Python 3.10 or newer (Ubuntu or Debian: `sudo apt install python3-venv`). `ffmpeg` is optional: it's only a backup for phones that can't read their own video.

## 3. Start it

```bash
./run.sh
```

Open the address it prints. On the computer itself that is `http://localhost:8000`. Phones on the same Wi-Fi use the `http://192.168...` address.

## 4. Sign in and add gear

1. Tap **Admin** (top or bottom bar) and sign in with the ID and password from step 2. Type just the ID, for example `admin`.
2. **+ Add gear**: name, category, how many pieces you have, a photo.
3. Share the address with your team. Anyone can browse and take gear by typing their name. No accounts are needed for borrowers.

For Face ID, the laptop webcam view and the AI video recording, phones need HTTPS: see [Phones and HTTPS](phones-and-https.md). Plain `http://` works for everything else, using the phone's normal camera picker.

## Non-interactive install (scripts, servers)

```bash
SHELFIE_NAME="Acme Studio" ADMIN_ID=admin ADMIN_PASSWORD='choose-a-long-one' \
SHELFIE_PORT=8000 SHELFIE_AI=off ./install.sh --yes
```

If you leave `ADMIN_PASSWORD` out, a random one is generated and printed at the end.

## Forgot the admin password?

On the server, from the `selfhost` folder:

```bash
venv/bin/python -m devserver.cli set-password --id admin
```

## Updating later

```bash
git pull
./install.sh --yes     # re-checks packages; keeps your data and settings
```
Your data lives in `selfhost/data/` and is never touched by updates. See [Running in production](production.md) for backups.
