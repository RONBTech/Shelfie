#!/usr/bin/env bash
# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
# One backup file with everything (database, photos, AI references, logo).   ./backup.sh [folder]
# Safe to run while the server is running.
set -euo pipefail
cd "$(dirname "$0")"
[ -d data ] || { echo "Nothing to back up yet (no data folder)."; exit 1; }
OUT="${1:-backups}"; mkdir -p "$OUT"
FILE="$OUT/shelfie-$(date +%Y%m%d-%H%M%S).tar.gz"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
mkdir "$TMP/data"
( cd data && for f in *; do [ "$f" = shelfie.sqlite ] || [ "$f" = thumbs ] || [ "${f#shelfie.sqlite-}" != "$f" ] || cp -R "$f" "$TMP/data/"; done )
python3 - "$TMP/data/shelfie.sqlite" <<'PY'
import sqlite3, sys
s = sqlite3.connect("data/shelfie.sqlite"); d = sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()
PY
tar -czf "$FILE" -C "$TMP" data
echo "Backup written: selfhost/$FILE"
echo "Restore: stop the server, then:  tar -xzf $FILE   (from the selfhost folder)"
