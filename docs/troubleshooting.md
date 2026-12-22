# Troubleshooting

**`./install.sh`: "venv module is missing"**: `sudo apt install python3-venv python3-pip`.

**"Wrong ID or password" on the Admin sign-in**: type only the ID (`admin`), not an email, and remember the password is case-sensitive. Phone keyboards often capitalise the first letter. Reset it: `venv/bin/python -m devserver.cli set-password`.

**The phone can't open the address**: use the `http://192.168...` address the server printed, on the same Wi-Fi. Check the server's firewall allows the port (`sudo ufw allow 8000`). Some guest Wi-Fi networks block devices from reaching each other.

**"crypto.randomUUID is not a function" or no Face ID on a phone**: you're on plain HTTP. Update to the latest version, which fixes the first, and see [Phones and HTTPS](phones-and-https.md) for the second.

**No Scan button**: AI scan isn't installed (`SHELFIE_AI=off`). Run `./install.sh` again and choose AI.

**Scan says "not recognised" a lot**: items need a recognition video (Edit gear → Record video). See [AI scan](ai-scan.md).

**"The video is too short / too long"**: record 5 to 20 seconds. **Upload fails on a phone that can't read its own video**: the whole file is sent instead; behind a proxy raise its upload size limit to 200 MB, and install `ffmpeg` on the server.

**First scan is slow**: the model downloads once (about 90 MB).

**Changed `shelfie.env` but nothing changed**: restart `./run.sh`.

**Something else**: run `./run.sh` in a terminal and read the output, then open an issue with it.
