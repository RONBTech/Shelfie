# Admin guide

## Roles

| Role | What they can do |
|---|---|
| **Main admin** | Everything, including adding Admins and Managers. Created by the installer |
| **Admin** | Add, edit and delete gear, units and logs. Approve requests, and switch approval on or off |
| **Manager** | Add and edit gear and units, help with returns. Can see requests and their log, but not answer them |
| **Everyone else** | Browse, take, return, book. No account needed |

## Add admins and managers

**Admin → Team → Add an admin or manager.** Type an ID (like `ramesh`) or a Gmail address, pick the role, set their password, and tick the box if they should get an email when gear is taken. They sign in under **Admin** with just that ID.

Command line alternative (on the server, from `selfhost/`):
```bash
venv/bin/python -m devserver.cli add-user --id ramesh --role manager
venv/bin/python -m devserver.cli list-users
venv/bin/python -m devserver.cli set-password --id ramesh
```

## Add gear

**Admin → + Add gear.** Name, category, a short description, **how many pieces** you own, and a photo. Each piece becomes a unit (#1, #2, ...), so two identical lenses are one item with two units. Different models (for example a mark 1 and a mark 2) should be separate items.

Later, on **Admin → Gear**: edit or delete an item, add a unit, mark a unit **Needs repair** (hidden from borrowing until you mark it repaired).

If you installed the AI scan, the form also has **Recognition video** and **Same as other gear**: see [AI scan](ai-scan.md).

## Borrowing

- **Take**: pick gear, enter your name, what it's for, when you'll return it (required), the condition **in your own words** (for example "Good, all parts, small scratch on the screen"), and at least one photo of it. What people write is saved with their name and photo as what they confirmed.
- **Return**: the same, in reverse. Tick **Needs repair** for damaged gear.
- **Scan, then Take or Return**: with the AI scan, one photo does both jobs. Tap **Scan**, choose **Single** (one item) or **Multiple** (several in one photo) and the camera opens. Then tap **Take** (or **Return** if it's out), and the scan photo is already attached as the condition photo. Scans just say "FX3", never "FX3 #2": Shelfie picks a free unit when taking, and when returning it picks the one that person has out. If several people have the same gear out, the Return form asks whose it is.
- **Missing pieces**: things taken together are linked. If a return photo has the camera but not the battery taken with it, the scan says "Taken with it, not in your photo: battery", and the Return form notes what is still out.
- The **unit condition** in Admin → Gear (Excellent / Good / Fair / Damaged) is set by admins. Takes and returns don't change it.
- **Book**: reserve gear for later. The person who booked can cancel on the same phone; admins can cancel any booking.
- **Select several** items with the checkboxes, then Take or Book them together.

### Admin approval before gear is taken

**Admin → Requests** has one switch for all gear. It is **off** at first: anyone can take gear straight away.

When it is **on**:

1. The Take form becomes a request. The person fills in the same form, photo included, and the gear is held for them. Nobody else can ask for it meanwhile.
2. Admins see it under **Requests** and tap **Approve** or **Decline** (with a reason if you like). Turn on **Alerts** on your phone to be notified of new requests.
3. Once approved, the gear is recorded as taken and the person is told they can take it: on the page, and as a notification if their phone allows it. The return reminders start then.

An admin who is signed in takes gear directly. That is logged as approved by themselves.

The **Log** under the same tab shows who asked, when, what the answer was, who gave it and when, and every time the switch was turned on or off. It can't be edited in the website, and it stays when gear or checkout records are deleted.

Shelfie can't lock a shelf. Someone can still walk off with gear, but then there is no approval in the log.

### The condition photo must show the gear

When the AI scan is on, Take and Return are refused if the photo does not show the gear ("We can't see Sony FX3 in your photo…"). It compares the photo with the gear's catalogue photo and enrolment video, and also looks at each object in the photo, so gear that is small in the frame still passes. The server checks again when the take or return is saved, so it cannot be skipped.

- Gear with no catalogue photo and no enrolment video can't be checked, so it is let through. Add a photo or video to turn the check on for it.
- It checks that the right gear is in the picture, not that nothing else is. Someone determined can still photograph a picture of the gear.
- Settings (in `shelfie.env`): `SHELFIE_VERIFY_PHOTOS=off` turns it off. `VERIFY_MIN_SIM` (default 0.60) is how much the photo must look like the gear, and `VERIFY_MARGIN` (default 0.02) how close a look-alike model may score before it is refused. Raise the first if wrong photos get through, lower it if good photos are refused.

## Change the name and logo

- **Name**: set during install. To change it, edit `shelfie.env` (in the repo folder, next to `selfhost/`), change `SHELFIE_NAME`, and restart.
- **Logo**: Shelfie ships with the RONB Tech logo. To use your own, put your picture in `selfhost/data/brand/` named `logo.png` (or `.svg`, `.jpg`). Reload the page. Square images look best.

## Passwords

- Your own: **Admin → Password**.
- Someone else's: **Team → Reset password**.
- Locked out entirely: [Quick start → Forgot the admin password](quick-start.md).

## Return reminders and late alerts

No emails are involved. Borrowers are never asked for an address.

- **Borrowers:** when someone takes gear, their phone is asked to allow notifications (once). After that it is reminded an hour before the return time, when the gear is late, and again every 6 hours (up to 8 times) until it is returned, even if the website is closed. If they refuse, or their phone can't do it, they are told reminders are off and to return it on time.
- **You:** in **Admin**, tap **Alerts** on your own phone to be notified once for every item that becomes late, and (admins) for every new request.
- **Needs HTTPS**, because browsers only allow notifications on secure sites ([Phones and HTTPS](phones-and-https.md)). On iPhones the person must first add Shelfie to the Home Screen (Share, then Add to Home Screen; iOS 16.4 or newer).
- **Use one fixed web address.** Notifications are tied to it, so a temporary tunnel address that changes means people stop receiving reminders.
- The server must be running. Reminders are checked every minute.
- Settings (in `shelfie.env`): `SHELFIE_PUSH=off` turns it off, `SHELFIE_REMIND_EVERY_HOURS=6`, `SHELFIE_REMIND_MAX=8`.
- The old email alerts (`api/notify-take.js`) only belong to the unfinished Supabase setup, see [Supabase mode](supabase-mode.md).

## Good to know

- Staff and borrowers type their name; there is no password for them. Anyone who can reach the site can take gear (or ask to, when approval is on), so keep it on your office network, or behind a VPN, unless you want it public.
- Face ID on a phone only remembers a name on that phone for convenience. It is not a security login.
