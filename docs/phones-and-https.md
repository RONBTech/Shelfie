# Phones and HTTPS

Shelfie works over plain `http://` on your office Wi-Fi. A few phone features are only allowed by browsers on **HTTPS** (or `localhost`):

| Needs HTTPS | Without it |
|---|---|
| Face ID / Touch ID to remember your name | You type your name each time |
| Return reminders as notifications (even with the page closed) | The person is told reminders are off |
| The webcam view on laptops | A file picker opens instead |
| Installing it as an app on the home screen | You can still bookmark it |

Pick one of these ways to get HTTPS. All keep your data on your own machine.

**Use one address that never changes.** Reminders, the Home Screen app and Face ID sign-in are all tied to the address. If it changes, everyone has to set them up again.

## Option A: Cloudflare Tunnel (free, your own domain, works from anywhere)

You need a free Cloudflare account and a domain whose DNS is on Cloudflare. No ports to open, and the server can sit behind any router.

1. In the Cloudflare dashboard go to **Zero Trust → Networks → Tunnels → Create a tunnel**, choose **Cloudflared**, and give it a name.
2. Under **Public hostname**, pick a subdomain (for example `gear.yourdomain.com`), type **HTTP**, URL `localhost:8000` (use your port).
3. Copy the token from the install command it shows (the long text after `--token`).
4. Add it to `shelfie.env`: `CLOUDFLARE_TUNNEL_TOKEN=<the token>`. Keep this file private.
5. Start the server with `selfhost/run.sh` and the tunnel with `selfhost/tunnel.sh`.

Cloudflare's free plan accepts uploads up to 100 MB, so keep enrolment videos under 100 MB (about a minute of 1080p).

Without a token, `tunnel.sh` gives a temporary `trycloudflare.com` address. It's fine for a quick try, but it changes every restart.

## Option B: Tailscale Funnel (free, no domain, works from anywhere)

1. Install [Tailscale](https://tailscale.com/download) on the server only and sign in.
2. Run `sudo tailscale funnel --bg 8000` (use your port). Allow Funnel when it asks.
3. It prints a fixed `https://<machine>.<tailnet>.ts.net` address that anyone can open.

To keep it private instead, use `tailscale serve --bg 8000` and install Tailscale on every phone.

## Option C: your own domain with Caddy (public or office network)

You need a domain name (or subdomain) pointing at the server, and ports 80 and 443 reachable.

1. Install [Caddy](https://caddyserver.com/docs/install).
2. Copy `selfhost/Caddyfile.example` to `Caddyfile`, put your domain in it.
3. `caddy run --config Caddyfile` (or run it as a service). Caddy gets and renews the certificate automatically.

## Option D: a reverse proxy you already have (nginx, Traefik)

Point it at `http://127.0.0.1:8000` and pass the `Host` and `X-Forwarded-Proto` headers. Allow request bodies of at least 200 MB so enrolment videos can upload.

## Add to home screen

- **iPhone (Safari):** Share → Add to Home Screen.
- **Android (Chrome):** menu → Install app or Add to Home screen.
