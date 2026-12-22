<div align="center">

<img src="docs/images/banner.svg" alt="Shelfie: snap a photo, take the gear" width="100%">

<br>

[![License: MIT](https://img.shields.io/badge/license-MIT-e5383d?style=for-the-badge)](LICENSE)
[![Tests](https://img.shields.io/github/actions/workflow/status/RONBTech/shelfie/tests.yml?branch=main&style=for-the-badge&label=tests)](https://github.com/RONBTech/shelfie/actions/workflows/tests.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](docs/quick-start.md)
[![Self-hosted](https://img.shields.io/badge/self--hosted-no%20cloud%20needed-2ea44f?style=for-the-badge)](docs/quick-start.md)
[![Mobile first](https://img.shields.io/badge/mobile-first-111216?style=for-the-badge&logo=apple&logoColor=white)](#-screenshots)
[![Made by RONB Tech](https://img.shields.io/badge/made%20by-RONB%20Tech-e5383d?style=for-the-badge)](https://github.com/RONBTech)

**[Quick start](docs/quick-start.md)** · **[Guides](docs/README.md)** · **[AI scan](docs/ai-scan.md)** · **[Report a bug](https://github.com/RONBTech/shelfie/issues)**

</div>

---

## What is Shelfie?

Studios and offices lose track of cameras, lenses, mics and batteries. Shelfie is a small web app that fixes that: people **take and return gear from their phone**, everyone can see **who has what and when it's due back**, and an optional **AI scan** works out which item is in a photo.

It runs on one computer you own. There is no cloud account, no subscription and nothing to build. Your data stays in a single folder.

## ✨ Features

| | |
|---|---|
| 📱 **Phone-first** | Designed for one-handed use: bottom tab bar, bottom-sheet forms, big tap targets. Works in any browser. |
| 📸 **Condition photos** | Taking or returning gear needs a photo and the condition in the person's own words, so damage is never a mystery. With the AI scan, the scan photo is the condition photo: one photo does both. Camera only, no gallery uploads. |
| ⏰ **Return reminders** | Taking gear needs a return time, and the phone is then reminded automatically: a notification an hour before, when it's late, and every few hours until it's back, even with the page closed (needs HTTPS). Phones that can't get notifications are told so. No emails or accounts. Managers can switch on late-gear alerts on their own phone. |
| 🔍 **AI scan** | Film each item once. After that, point a camera at it and Shelfie suggests the right gear from *your* catalogue. A person always confirms. |
| 🗓️ **Bookings** | Reserve gear for next week. Clashes with other bookings and with gear still out are blocked. |
| ☑️ **Multi-select** | Tick several items and take or book them together. |
| ✅ **Approval** | Optional: one switch makes every Take wait for an admin, with a log of who asked, who approved, and when. |
| 🔐 **Roles** | Main admin, admin and manager, with password sign-in. Borrowers just type a name, no accounts to manage. |
| 🧑‍🤝‍🧑 **Interchangeable gear** | Two identical lenses? Mark them "same as" and a scan just gives out whichever is free. |
| 🏷️ **Your branding** | Your company name and logo. |
| 💾 **One-file backups** | `./backup.sh` copies the database, photos and AI memory, even while running. |
| 🧩 **No build step** | Plain HTML, CSS and JavaScript on a small Python server. Easy to read and change. |

## 📸 Screenshots

<div align="center">
<img src="docs/images/mobile-gear.jpg" alt="Gear list on a phone" width="205">
<img src="docs/images/mobile-scan.jpg" alt="AI scan recognising a camera" width="205">
<img src="docs/images/mobile-take.jpg" alt="Take gear form" width="205">
<img src="docs/images/mobile-taken.jpg" alt="Gear that is out, late items first" width="205">
<br><sub><b>Browse</b> &nbsp;·&nbsp; <b>Scan to find gear</b> &nbsp;·&nbsp; <b>Take it, with a photo</b> &nbsp;·&nbsp; <b>See who has what</b></sub>
<br><br>
<img src="docs/images/desktop-gear.jpg" alt="Gear catalogue on a laptop" width="860">
<br><sub>The same app on a laptop</sub>
<br><br>
<img src="docs/images/desktop-admin.jpg" alt="Admin panel on a laptop" width="860">
<br><sub>Admin: gear, requests, team and logs</sub>
</div>

<sub>Names in the screenshots are made up.</sub>

## 🚀 Install in 5 minutes

You need one computer that stays on (Linux or macOS; on Windows use [Docker](docs/docker.md) or WSL).

```bash
git clone https://github.com/RONBTech/shelfie.git
cd shelfie/selfhost
./install.sh      # asks for your company name and admin password
./run.sh          # then open the address it prints
```

That's it. Sign in under **Admin**, tap **+ Add gear**, and share the address with your team.
The installer checks Python, sets up the admin account, and can install the AI scan.
Prefer containers? `docker compose up -d --build` ([guide](docs/docker.md)).

## 🤖 How the AI scan works

1. **Teach it once.** Film a 10 to 20 second video turning the item while you add it. Shelfie keeps about 20 sharp, varied frames.
2. **Scan.** Point a phone at gear. Shelfie compares the photo with what it has seen and suggests a match from your catalogue.
3. **Confirm.** You always check the result, and unsure answers are labelled *uncertain* instead of guessed. Corrections are saved so you can review them later.

It never invents products, never checks anything out on its own, and everything runs on your own server.
Read [AI scan](docs/ai-scan.md) for filming tips and the honest limits.

## 📚 Documentation

| Guide | What's in it |
|---|---|
| [Quick start](docs/quick-start.md) | Install, first sign-in, add gear |
| [Admin guide](docs/admin-guide.md) | Roles, adding people, branding, passwords |
| [AI scan](docs/ai-scan.md) | Filming videos, look-alike gear, limits |
| [Phones and HTTPS](docs/phones-and-https.md) | Face ID, laptop webcam, add to home screen |
| [Docker](docs/docker.md) | Run it in a container |
| [Production](docs/production.md) | Keep it running, backups, updates, security |
| [Troubleshooting](docs/troubleshooting.md) | Common problems |

## 🗂️ Repository layout

| Folder | What it is |
|---|---|
| `index.html`, `app.js`, `styles.css`, `config.js` | The website, no build step |
| `selfhost/` | The server and installer: database, login, photo storage |
| `recognition/` | The AI scan service ([developer README](recognition/README.md)) |
| `docs/` | Guides and images |
| `supabase/`, `api/` | Legacy cloud files, **not ready**, see [Supabase mode](docs/supabase-mode.md) |

## ⚠️ Status

Shelfie is young. Honest notes:

- The AI scan was checked on synthetic variations of product photos, not yet on large amounts of real phone footage. Expect more "uncertain" answers on look-alike gear and small accessories.
- Linux is the tested server platform. macOS should work; Windows works via Docker or WSL. The Docker files have not been test-built yet.
- The server is built for small teams (a few to a few dozen people), not thousands.

## 🤝 Contributing

Bug reports, ideas and pull requests are welcome. Run the tests with `cd recognition && python -m pytest -q`.
The project is small and readable: most of the interface lives in `app.js`, and the server rules are in `selfhost/devserver/rpc.py`.

## 📄 License

Made by **Shrijan Pandey** at **[RONB Tech](https://github.com/RONBTech)**. Released under the [MIT License](LICENSE): free to use, change and share, as long as you keep the copyright notice (it is also at the top of every source file).
The RONB Tech name and logo are trademarks of RONB Tech and are not covered by the MIT license. Replace the logo when you deploy for your own company (see the [Admin guide](docs/admin-guide.md)).

<div align="center"><sub>Shelfie, snap a photo, take the gear.</sub></div>
