<img src="docs/images/hero.svg" alt="Shelfie. Snap a photo, take the gear. A camera has left the shelf, and its label says Maya has it and will be back by 6 PM." width="100%">

<br>

<p align="center">
<a href="#set-it-up"><img src="docs/images/button-start.svg" alt="Set it up" height="46"></a>
&nbsp;
<a href="docs/README.md"><img src="docs/images/button-guides.svg" alt="Read the guides" height="46"></a>
</p>

<br>

Shared equipment goes missing in small ways. Someone borrows a lens, someone else needs it, and nobody can say where it is.

**Shelfie gives every shelf a memory.** People take and return gear from their phone, and everyone can see who has what and when it's due back. One photo recognises the item, proves it was there and records its condition. There are no stickers to print and no codes to scan.

It runs on one computer you own. No cloud account, no subscription.

<br>

## From shelf to shoot

<img src="docs/images/steps.webp" alt="Three phone screens. The gear list shows what is ready, the Take form records the purpose, return time, condition and photo, and the Taken screen shows who has what." width="100%">

1. **Find it.** Browse the list, or tap **Scan** and point the camera at the gear.
2. **Take it.** Say when you'll bring it back and what condition it's in. Your scan photo is already attached.
3. **Everyone knows.** Name, return time, condition and photo, with late gear at the top.

Borrowers type their name and nothing else. They never need an account.

<br>

## It learns your gear

Film an item once, for 10 to 20 seconds, turning it in your hand. Shelfie finds the item in each frame and ignores your hand and the room. From then on it recognises that item in a photo, and can pick out several at once.

When it isn't sure, it says so and asks. A person always confirms, and nothing is taken without them.

> In a test with 21 real handheld photos of six items, two of them black Sony cameras, single scans named the right one in **16 of 17** photos. The miss was a camera seen from underneath, which its video barely showed. [How it works, and its limits](docs/ai-scan.md)

The AI is optional and runs on your own server. Photos never leave it.

<br>

## Made for the people who run the shelf

<img src="docs/images/laptop.webp" alt="Shelfie on a laptop: the gear catalogue, with the admin panel behind it" width="100%">

<table>
<tr><td width="30%"><b>Reminders</b></td><td>The borrower's phone is reminded an hour before the return time, and again while the gear is late, even with the page closed. It needs HTTPS and their permission, but never an email address.</td></tr>
<tr><td><b>Approval</b></td><td>One switch makes every request wait for an admin, with a log of who asked, who approved and when.</td></tr>
<tr><td><b>Bookings</b></td><td>Reserve gear for next week. Clashes with other bookings, or with gear that's still out, are blocked.</td></tr>
<tr><td><b>Identical gear</b></td><td>Three of the same camera? A scan says which model it is and gives out whichever one is free.</td></tr>
<tr><td><b>Roles</b></td><td>Main admin, admin and manager, each with a password.</td></tr>
<tr><td><b>Your name on it</b></td><td>Use your own company name and logo.</td></tr>
<tr><td><b>Simple backups</b></td><td>One command saves the database, photos and everything the AI has learned.</td></tr>
</table>

<br>

## Set it up

You need one computer that stays on, with Linux or macOS and Python 3.10 or newer. On Windows, use [Docker](docs/docker.md) or WSL.

```bash
git clone https://github.com/RONBTech/Shelfie.git
cd Shelfie/selfhost
./install.sh
./run.sh
```

The installer asks for your company name, an admin password, and whether you want the AI scan (about 1.5 GB more to download). Then open the address it prints, sign in under **Admin**, add your gear and share the address with your team.

Reminders, Face ID and filming inside the app need a secure address. [Phones and HTTPS](docs/phones-and-https.md) shows free ways to get one.

<br>

## Good to know before you start

- **Keep it private.** Borrowers aren't asked for a password, so anyone who can reach the address can take gear. Keep it on your office network or behind a VPN, or turn on approval.
- **It's built for small teams,** from a few people to a few dozen.
- **Linux is the tested platform.** macOS should work. The Docker files haven't been test-built yet.
- **Look-alikes are harder.** Expect more "uncertain" answers with similar gear and small accessories.

<br>

## Guides

| Using it | Running it |
|---|---|
| [Quick start](docs/quick-start.md) | [Running in production](docs/production.md) |
| [Admin guide](docs/admin-guide.md) | [Docker](docs/docker.md) |
| [AI scan](docs/ai-scan.md) | [Phones and HTTPS](docs/phones-and-https.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Recognition service](recognition/README.md) |

<br>

## Change it, improve it

Shelfie is plain HTML, CSS and JavaScript on a small Python server, with nothing to build. Most of the interface is in `app.js`, the server rules are in `selfhost/devserver/rpc.py`, and the AI is in `recognition/`. The `supabase/` and `api/` folders belong to a cloud version that [isn't ready](docs/supabase-mode.md).

Bug reports, ideas and pull requests are welcome in [Issues](https://github.com/RONBTech/Shelfie/issues). To run the tests:

```bash
cd recognition && python -m pytest -q
```

## Licence

Shelfie is released under the [MIT License](LICENSE): use it, change it and share it, as long as you keep the copyright notice. The RONB Tech name and logo are trademarks and aren't part of that licence, so [use your own logo](docs/admin-guide.md#change-the-name-and-logo) when you run it for your company.

<sub>Names in the screenshots are made up.</sub>

<br>

<p align="center">
<a href="https://github.com/RONBTech"><img src="assets/logo.png" alt="RONB Tech" width="64"></a><br>
Made by Shrijan Pandey at <a href="https://github.com/RONBTech">RONB Tech</a>
</p>
