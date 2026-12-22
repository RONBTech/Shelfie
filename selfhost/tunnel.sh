#!/usr/bin/env bash
# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
# Put Shelfie on the internet over HTTPS with Cloudflare Tunnel. Run it next to run.sh.
#
# Fixed address (recommended): make a tunnel in the Cloudflare dashboard, point its public hostname
# at http://localhost:8000, and put its token in ../shelfie.env as CLOUDFLARE_TUNNEL_TOKEN=...
# See docs/phones-and-https.md.
#
# Without a token you get a temporary trycloudflare.com address that changes every time this
# starts. Phones then lose their reminders and Home Screen app, so use it only to try things out.
set -euo pipefail
cd "$(dirname "$0")"
[ -f ../shelfie.env ] && { set -a; . ../shelfie.env; set +a; }
PORT="${SHELFIE_PORT:-8000}"

BIN="$(command -v cloudflared || true)"
[ -z "$BIN" ] && [ -x "$HOME/.local/share/shelfie-tunnel/cloudflared" ] && BIN="$HOME/.local/share/shelfie-tunnel/cloudflared"
if [ -z "$BIN" ]; then
  echo "cloudflared is not installed. Get it from:"
  echo "  https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"
  exit 1
fi

if [ -n "${CLOUDFLARE_TUNNEL_TOKEN:-}" ]; then
  echo "  Starting the Cloudflare tunnel (your fixed address)."
  # the token goes in the environment, not the command line, so other users can't read it in ps
  TUNNEL_TOKEN="$CLOUDFLARE_TUNNEL_TOKEN" exec "$BIN" tunnel --no-autoupdate run
fi

echo "  No CLOUDFLARE_TUNNEL_TOKEN in shelfie.env: using a TEMPORARY address."
echo "  It changes every restart, and phones lose reminders and the Home Screen app when it does."
echo "  Look for the https://....trycloudflare.com line below."
echo
exec "$BIN" tunnel --no-autoupdate --url "http://localhost:$PORT"
