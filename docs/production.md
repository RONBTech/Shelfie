# Running in production

For a team of a few to a few dozen people on one server.

## Keep it running

**Linux (systemd):** copy `selfhost/shelfie.service.example` to `/etc/systemd/system/shelfie.service`, replace `CHANGE_ME` with your user and the path, then `sudo systemctl enable --now shelfie`. Logs: `journalctl -u shelfie -f`.

**macOS / simple:** run `./run.sh` in `tmux` or a login item.

## HTTPS

See [Phones and HTTPS](phones-and-https.md).

## Backups

```bash
cd selfhost && ./backup.sh              # writes selfhost/backups/shelfie-<date>.tar.gz
```
It's safe to run while the server is on. Schedule it with cron, for example daily at 2am:
```
0 2 * * * cd /home/YOU/shelfie/selfhost && ./backup.sh >/dev/null
```
Copy the backup files off the machine too. **Restore:** stop the server, then `tar -xzf backups/<file>.tar.gz` from `selfhost/`, then start it.

## Updates

```bash
git pull && cd selfhost && ./install.sh --yes && sudo systemctl restart shelfie
```
Take a backup first.

## Security notes

- Borrowers have no passwords by design. Keep the site on your office network or behind a VPN (Tailscale works well) unless you accept that anyone with the link can take gear.
- Admin and manager actions need a signed-in account with a role.
- Use long admin passwords. Sessions last up to 30 days.
- After 8 wrong passwords for one account (or 20 from one address) in 15 minutes, sign-in is refused for up to 15 minutes, even with the right password. Restarting the server clears this.
- Photos are saved without the web address in front, so changing the address (a new domain or tunnel) doesn't break them.
- The server stores everything (including photos) in `selfhost/data/`. Protect that folder like any business data.
- There is a limit on upload sizes (25 MB for photos, 150 MB for enrolment videos).
- This server is a compact, single-process implementation built for small teams. It is not meant for thousands of users.

## Where things are

| What | Where |
|---|---|
| Settings | `shelfie.env` (next to the `selfhost` folder) |
| Database, photos, logo, AI memory | `selfhost/data/` |
| Admin credentials file (only if generated at first start) | `selfhost/data/credentials.txt` |
