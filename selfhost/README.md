# Shelfie server

The installer and server that runs everything on one computer. See the guides in [../docs](../docs/README.md), starting with the [Quick start](../docs/quick-start.md).

```bash
./install.sh     # first time (also used to update)
./run.sh         # start
./tunnel.sh      # HTTPS address via Cloudflare Tunnel (see docs/phones-and-https.md)
./backup.sh      # backup
venv/bin/python -m devserver.cli --help   # admin commands: set-password, add-user, list-users
```

`devserver/` is a compact stand-in for the Supabase API (REST, login, storage, the checkout/return/booking
functions) on SQLite, so the website code runs unchanged. Settings live in `../shelfie.env`, data in `data/`.
