# HomeLab

A self-hosted Raspberry Pi dashboard for the home network: see who's on the Wi-Fi, watch the security camera, and store files, all behind one login.

**Stack:** FastAPI · vanilla JS · SQLite · Docker Compose · go2rtc · FileBrowser Quantum

## Features

- **Network clients:** live list of devices on the router
- **Camera feed:** RTSP-to-WebRTC stream via go2rtc
- **File storage:** upload, download and stream media, with per-user folder isolation
- **Encrypted folders:** passphrase-protected, AES-256-GCM, file names hidden on disk
- **Accounts:** admin and member roles, bcrypt passwords, login lockout

## Run

```bash
cp .env.example .env
cp deploy/go2rtc.yaml.example deploy/go2rtc.yaml
docker compose -f deploy/docker-compose.yml up -d --build
```

Open <http://localhost:8000>. Change the default FileBrowser credentials (`admin`/`admin`) first.

## Test

```bash
pip install -r requirements-dev.txt && pytest
```
