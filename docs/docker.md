# Docker

Good for Windows and for servers that already run containers.

```bash
git clone https://github.com/RONBTech/shelfie.git
cd shelfie
cat > .env <<EOF2
ADMIN_ID=admin
ADMIN_PASSWORD=choose-a-long-password
SHELFIE_NAME=Acme Studio
SHELFIE_PORT=8000
SHELFIE_AI=off
EOF2
docker compose up -d --build
```

Open `http://localhost:8000` and sign in as `admin`.

- **Data** is stored in the `shelfie-data` volume. Back it up with `docker run --rm -v shelfie-data:/data -v "$PWD":/out alpine tar czf /out/shelfie-data.tgz -C /data .`
- **AI scan:** set `SHELFIE_AI=on` in `.env` and rebuild (`docker compose up -d --build`). The image gets much larger. AI scan is only tested on x86-64 Linux; on Apple Silicon or ARM it may not build.
- **Admin password** is read only the first time, when the database is empty. To change it later: `docker compose exec shelfie python -m devserver.cli set-password --id admin`
- **Logo:** copy a file into the volume: `docker compose cp logo.png shelfie:/data/brand/logo.png`

> **Status:** the Docker files were written carefully but have **not been test-built** by the author (no Docker was available). If the build fails, please open an issue with the error.
