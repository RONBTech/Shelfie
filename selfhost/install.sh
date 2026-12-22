#!/usr/bin/env bash
# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
# Shelfie installer (Linux and macOS). Sets up the server on this machine in a few minutes.
#
#   ./install.sh                      asks a few questions
#   ./install.sh --yes                no questions: defaults + environment variables (see below)
#
# Non-interactive settings (environment variables):
#   SHELFIE_NAME="Acme Studio"  ADMIN_ID=admin  ADMIN_PASSWORD='at-least-8-chars'  SHELFIE_PORT=8000  SHELFIE_AI=on|off
set -euo pipefail
cd "$(dirname "$0")"
ENV_FILE="../shelfie.env"
YES=0; [ "${1:-}" = "--yes" ] && YES=1

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\n\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }
ask() { # ask "Question" default -> echoes answer
  if [ "$YES" = 1 ]; then echo "$2"; return; fi
  read -r -p "$1 [$2]: " a </dev/tty || true; echo "${a:-$2}"
}

say "Checking this computer"
command -v python3 >/dev/null || die "Python 3.10+ is required. Install it (https://www.python.org/downloads/) and run this again."
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' || die "Python 3.10 or newer is required (found $(python3 -V))."
python3 -c 'import venv, ensurepip' 2>/dev/null || die "Python's venv module is missing. On Ubuntu/Debian run: sudo apt install python3-venv python3-pip"
echo "Python OK: $(python3 -V)"
HAVE_FFMPEG=1; command -v ffmpeg >/dev/null || HAVE_FFMPEG=0

# Re-running on an existing install is an update: keep the old settings and the admin password.
UPDATE=0
if [ -f "$ENV_FILE" ]; then
  UPDATE=1
  _N="${SHELFIE_NAME:-}"; _P="${SHELFIE_PORT:-}"; _A="${SHELFIE_AI:-}"; _I="${ADMIN_ID:-}"
  set -a; . "$ENV_FILE"; set +a
  [ -n "$_N" ] && SHELFIE_NAME="$_N"; [ -n "$_P" ] && SHELFIE_PORT="$_P"; [ -n "$_A" ] && SHELFIE_AI="$_A"; [ -n "$_I" ] && ADMIN_ID="$_I"
  say "Existing install found: updating it (your data and admin password are kept)"
fi

say "Your settings"
NAME="${SHELFIE_NAME:-$(ask 'Company or team name (shown in the app)' 'Shelfie')}"
PORT="${SHELFIE_PORT:-$(ask 'Port to run on' '8000')}"
AI_DEFAULT=y
if [ -n "${SHELFIE_AI:-}" ]; then AI="$SHELFIE_AI"; else
  ans=$(ask 'Install AI scan (identify gear from a photo)? About 1.5 GB download (y/n)' "$AI_DEFAULT")
  case "$ans" in y|Y|yes|on) AI=on;; *) AI=off;; esac
fi
if [ "$AI" = on ] && [ "$HAVE_FFMPEG" = 0 ]; then echo "Note: ffmpeg is not installed. That is fine: phones pick the video frames themselves. ffmpeg is only a backup for phones that cannot (Ubuntu: sudo apt install ffmpeg)."; fi

ADMIN_ID="${ADMIN_ID:-$(ask 'Admin sign-in ID' 'admin')}"
GENERATED=0
if [ "$UPDATE" = 1 ] && [ -z "${ADMIN_PASSWORD:-}" ]; then
  SKIP_ADMIN=1
elif [ -z "${ADMIN_PASSWORD:-}" ]; then
  if [ "$YES" = 1 ]; then ADMIN_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_urlsafe(12))'); GENERATED=1
  else
    while true; do
      read -r -s -p "Admin password (min 8 characters, Enter = generate one): " p1 </dev/tty; echo
      if [ -z "$p1" ]; then ADMIN_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_urlsafe(12))'); GENERATED=1; break; fi
      [ ${#p1} -ge 8 ] || { echo "Too short."; continue; }
      read -r -s -p "Repeat it: " p2 </dev/tty; echo
      [ "$p1" = "$p2" ] && { ADMIN_PASSWORD="$p1"; break; } || echo "Those didn't match."
    done
  fi
fi
SKIP_ADMIN="${SKIP_ADMIN:-0}"
if [ "$SKIP_ADMIN" = 0 ]; then [ ${#ADMIN_PASSWORD} -ge 8 ] || die "ADMIN_PASSWORD must be at least 8 characters."; fi

say "Installing (this can take a few minutes)"
python3 -m venv venv
venv/bin/pip install --quiet --upgrade pip
venv/bin/pip install --quiet -r requirements.txt
if [ "$AI" = on ]; then
  echo "Installing the AI packages (large download)..."
  # An NVIDIA card with a working driver gets the GPU build (about 3 GB, scans several times faster).
  # Anything else gets the much smaller CPU build. SHELFIE_GPU=off forces the CPU build.
  if [ "$(uname -s)" = Linux ] && [ "${SHELFIE_GPU:-auto}" != off ] && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
    echo "Found an NVIDIA GPU: installing the GPU build of PyTorch."
    venv/bin/pip install --quiet torch
  elif [ "$(uname -s)" = Linux ]; then venv/bin/pip install --quiet torch --index-url https://download.pytorch.org/whl/cpu
  else venv/bin/pip install --quiet torch; fi
  venv/bin/pip install --quiet -r requirements-ai.txt
fi

say "Saving settings"
umask 077
cat > "$ENV_FILE" <<ENVEOF
SHELFIE_NAME="$NAME"
SHELFIE_PORT=$PORT
SHELFIE_AI=$AI
ADMIN_ID=$ADMIN_ID
SHELFIE_ID_DOMAIN=shelfie.local
ENVEOF
# the password is only used to create the admin once; it is not kept in the env file
set -a; . "$ENV_FILE"; set +a
if [ "$SKIP_ADMIN" = 0 ]; then venv/bin/python -m devserver.cli set-password --id "$ADMIN_ID" --password "$ADMIN_PASSWORD" >/dev/null; fi

IP=$(hostname -I 2>/dev/null | awk '{print $1}' || true); [ -n "$IP" ] || IP=$(ipconfig getifaddr en0 2>/dev/null || true)
say "Done."
echo "  Start it:       ./run.sh"
echo "  Open:           http://localhost:$PORT"
[ -n "$IP" ] && echo "  On your phone:  http://$IP:$PORT  (same Wi-Fi; see docs/phones-and-https.md for Face ID and the camera)"
echo "  Admin sign-in:  ID: $ADMIN_ID"
if [ "$SKIP_ADMIN" = 1 ]; then echo "  Password:       unchanged"
elif [ "$GENERATED" = 1 ]; then echo "  Password:       $ADMIN_PASSWORD   <- save it now, it is not shown again"
else echo "  Password:       the one you just chose"; fi
echo "  Reset later:    venv/bin/python -m devserver.cli set-password"
echo
echo "Guides: ../docs/README.md"
