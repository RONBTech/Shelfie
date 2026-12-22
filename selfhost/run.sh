#!/usr/bin/env bash
# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
# Start Shelfie. Settings come from ../shelfie.env (written by install.sh).
set -euo pipefail
cd "$(dirname "$0")"
[ -x venv/bin/python ] || { echo "Not installed yet. Run ./install.sh first."; exit 1; }
[ -f ../shelfie.env ] && { set -a; . ../shelfie.env; set +a; }
PORT="${SHELFIE_PORT:-8000}"
IP=$(hostname -I 2>/dev/null | awk '{print $1}' || true)
echo "  ${SHELFIE_NAME:-Shelfie} is starting"
echo "  On this computer:  http://localhost:$PORT"
[ -n "${IP:-}" ] && echo "  On your network:   http://$IP:$PORT"
echo
exec venv/bin/python -m uvicorn devserver.app:app --host "${SHELFIE_HOST:-0.0.0.0}" --port "$PORT" --proxy-headers --forwarded-allow-ips='*'
