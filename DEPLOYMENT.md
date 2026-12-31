# EDUWatch — Deployment guide

EDUWatch is one Python application (Flask + Socket.IO) with a MySQL/MariaDB database. The browser code (React,
no build step) is served by the same application, so **there is no separate frontend build**: deploying the backend
deploys the frontend too. The AI models ship in `models/` (YuNet, SFace, YOLOv8n ONNX); MediaPipe comes from pip.

There are three supported ways to run it:

| Way | Use it for | Address |
|---|---|---|
| A. Windows + XAMPP | development, a class on the same Wi-Fi | `http://localhost:5000`, `https://<LAN IP>:5443` |
| B. Linux server installer | a permanent address for students at home | `https://your-domain` (free certificate) |
| C. Docker Compose | any server or PC with Docker | `http://<host>:5000`, `https://<host>:5443` |

---

## 1. Requirements

- **Python 3.10–3.12** (3.11 recommended). MediaPipe does not support Python 3.13 yet.
- **MySQL 8 or MariaDB 10.4+** (XAMPP's MariaDB is fine).
- **CPU:** about 25 ms of face analysis per frame per core. At 2 frames per second, one core handles about 20 students; YOLOv8 adds about 80–150 ms once per student every 3 s.
  - 4 cores / 8 GB RAM is enough for one class of 60.
- **Disk:** recordings use about 0.7 MB per minute (1280×720, VP9/VP8).
- FFmpeg comes with the `imageio-ffmpeg` package in `requirements.txt`, so saved recordings get their length and can be seeked. Without it, EDUWatch still writes the length into the file itself.

## 2. Environment configuration (`.env`)

Copy `.env.example` to `.env`, then edit at least:

| Setting | What to put |
|---|---|
| `SECRET_KEY` | a long random string (`python -c "import secrets; print(secrets.token_hex(32))"`) |
| `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME` | your database login |
| `PUBLIC_URL` | the address students use, e.g. `https://eduwatch.example.com.np` (used in invite links and QR codes) |
| `HTTPS_ENABLED` | `true` on a PC (built-in certificate on port 5443); `false` behind nginx |
| `COOKIE_SECURE` | `true` when everyone uses https |

Useful optional settings:

| Setting | Default | Meaning |
|---|---|---|
| `ANALYSIS_WORKERS` | 4 | analysis threads (set to the number of CPU cores) |
| `ANALYSIS_FPS` | 2 | frames per second analysed per student (1 for very large classes) |
| `YOLO_MODEL` | yolov8s.pt | `yolov8n.pt` is 2.5× faster but finds fewer phones |
| `YOLO_PHONE_CONFIDENCE` | 0.35 | phone threshold (per class in the Control center) |
| `YOLO_EVERY` | 4 | only for old clients; browsers send a sharp frame for YOLO every 2 s |
| `YOLO_CONFIDENCE` | 0.45 | default confidence threshold (each class can override it in the Control center) |
| `DISABLE_YOLO` | false | turn object detection off completely |
| `ROOM_FPS` | 1 | classroom-camera frames per second |
| `RECORDINGS_DIR` | `recordings/` | where recordings are stored |
| `RECORDING_RETENTION_DAYS` | 30 | default retention (per class in the Control center) |
| `RECORDING_MAX_MB` | 4000 | a recording stops cleanly at this size |
| `LOG_DIR`, `BACKUP_DIR` | `logs/`, `backups/` | rotating logs and SQL backups |

Never commit `.env`. It holds passwords and the secret key.

## 3. Database setup

- **New installation:** import `database/eduwatch.sql`, either in phpMyAdmin (*Import*) or with:
  ```
  mysql -u root -p < database/eduwatch.sql
  ```
  This creates the `eduwatch` database with every table.
- **Upgrading from v5 or older:** **do not import the file again** (it recreates the database empty). Just start the new version. `app/migrate.py` adds the new tables, columns and indexes automatically and keeps all accounts and history.
- **Before any big change**, take a backup:
  ```
  python manage.py backup
  ```
- **Health check and safe clean-up:**
  ```
  python manage.py db-check
  python manage.py db-fix
  ```
  `db-fix` makes a full backup first.
- **Restore:** import the backup `.sql` file in phpMyAdmin, or run:
  ```
  mysql -u root -p eduwatch < backups/eduwatch-....sql
  ```

## 4. Model installation

Nothing to download. The repository contains:

- `models/face_detection_yunet_2023mar.onnx`: face detection
- `models/face_recognition_sface_2021dec.onnx`: face recognition
- `models/yolov8s.onnx` (default) and `models/yolov8n.onnx` (faster): YOLOv8 object detection (COCO), run by OpenCV DNN without PyTorch

MediaPipe Face Mesh is installed by `pip install -r requirements.txt`. To use a different YOLO model, export it to ONNX with Ultralytics, put it in `models/` and set `YOLO_MODEL` to its name (e.g. `yolov8s.pt` looks for `models/yolov8s.onnx`).

YOLOv8 weights are © Ultralytics, AGPL-3.0.

Check what loaded: *Control center → System status*.

## 5. Server start-up

### A. Windows + XAMPP

```powershell
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
python run.py
```
Run `allow-firewall.bat` once as administrator so phones on the same Wi-Fi can connect.

### B. Linux server with a permanent address (recommended for classes from home)

```bash
unzip eduwatch.zip && cd eduwatch
sudo bash deploy/install.sh --domain eduwatch.example.com.np --email you@example.com
```
The installer sets up everything you need:
- Python, MariaDB (database, user and schema) and `.env`
- nginx (HTTPS, WebSockets, large uploads) and a free Let's Encrypt certificate
- a systemd service that restarts EDUWatch after crashes and reboots
- the firewall

Commands for later:

| Task | Command |
|---|---|
| Status | `sudo systemctl status eduwatch` |
| Live log | `sudo journalctl -u eduwatch -f` (also `/opt/eduwatch/logs/`) |
| Update to a new version (data kept) | unzip it, then `sudo bash deploy/update.sh` inside it |
| Backup of database, uploads, recordings and faces | `sudo bash /opt/eduwatch/deploy/backup.sh` |

### C. Docker Compose

```bash
cp .env.example .env            # set SECRET_KEY, DB_PASSWORD (and DB_ROOT_PASSWORD, PUBLIC_URL)
docker compose up -d --build
docker compose logs -f app
```
- The `db` service imports `database/eduwatch.sql` the first time.
- The `app` service waits until the database is healthy.
- Uploads, recordings, reports, faces, logs, backups and certificates are kept in named volumes.
- To put it behind nginx with a domain, set `HTTPS_ENABLED=false` and proxy port 5000 (see `deploy/nginx-eduwatch.conf`).

Backups inside Docker:
```
docker compose exec app python manage.py backup
```
They are saved in the `backups` volume.

## 6. How long-running work is kept off web requests

- **Frame analysis:** face detection and recognition, Face Mesh, YOLOv8 and the classroom camera run in a thread pool (`ANALYSIS_WORKERS`), one frame in flight per student. Extra frames are dropped rather than queued, so the server never falls behind.
- **Media:** relayed audio and video and screen sharing are fanned out by Socket.IO events, not HTTP requests.
- **Recordings:** uploaded in 4-second pieces (each request is small). The duration repair (FFmpeg) runs in a background thread.
- **Housekeeping:** a daemon thread runs every minute. It marks interrupted recordings and deletes expired ones.
- **Reports:** PDF reports are generated on request (a few hundred milliseconds for a term of data).

## 7. Security checklist

Already in place:
- passwords hashed
- CSRF tokens on every form and API call
- a strict Content Security Policy (no inline scripts or styles)
- same-origin Socket.IO, and role checks on every route
- recordings and reports are served only to their owner, or to class members when a recording is shared
- every control action is written to `audit_log`

You must do:
- set a strong `SECRET_KEY` and database password
- use HTTPS, and set `COOKIE_SECURE=true` behind https
- keep the server updated
- back up regularly (`deploy/backup.sh`, or a cron job running `python manage.py backup`)

## 8. Monitoring

- `GET /health` returns 200 when the app is up (used by Docker and by `deploy/install.sh`).
- *Control center → System status*: live meetings, students analysed, classroom cameras, busy workers, disk free, recording storage, database size, recent errors.
- Logs:
  - `logs/eduwatch.log` (info and above, 5 × 5 MB rotation)
  - `logs/errors.log` (warnings and errors)

## 9. Troubleshooting

| Problem | Fix |
|---|---|
| `Cannot use the MySQL database` at start | Start MySQL (XAMPP), check `DB_*` in `.env`, and import `database/eduwatch.sql` once |
| `No suitable Python runtime found` | Install Python 3.11 (3.13 is not supported by MediaPipe) |
| Phones not detected | Open *Control center → Test object detection* and hold the phone up: it must be visible and not tiny. Lower the phone threshold in Class settings (e.g. 0.30) |
| YOLOv8 shows *Off* in System status | `models/yolov8n.onnx` is missing or corrupt (copy it again), or `DISABLE_YOLO=true` |
| Phones cannot open `localhost` | Use the `https://<LAN IP>:5443` address printed at start-up; for other houses, use a server (B) |
| Camera blocked in the browser | The address must be https (or localhost); accept the certificate warning once |
| Recording button says not available | Use Chrome, Edge or Firefox on a computer; Safari on iPhone cannot record |
| Recording is *interrupted* | The instructor's window was closed or lost its connection; the recorded part is kept |
| Recordings show 0:00 / ∞ or cannot be seeked | Run `pip install -r requirements.txt`, then `python manage.py fix-recordings` to repair earlier recordings |
| Analysis is slow / students show *Unclassified* for long | Raise `ANALYSIS_WORKERS` to the number of cores, lower `ANALYSIS_FPS` to 1, or raise `YOLO_EVERY` |
| `db-check` reports problems | Run `python manage.py db-fix` (a backup is made first) |


## Why not Vercel?

EDUWatch is one long-running server: live meetings keep their state in memory, video and audio go over a WebSocket for the whole class, and recordings, uploads and face data are files on disk. Vercel runs code as short-lived functions instead:

* Every function, including an open WebSocket, stops at its maximum duration (5 minutes on the free plan), so a class would be cut off.
* Several copies of a function can run at once, and they don't share memory, so students in one class could land on different copies and not see each other.
* There is no lasting disk for recordings, uploads or face images, and no MySQL/MariaDB database.
* Requests are limited to 4.5 MB.

Making EDUWatch fit would mean rewriting the backend (an outside database, file storage and real-time service), which is not what this upgrade is for. Use one of these instead. They all run the project unchanged:

| Option | Notes |
|---|---|
| Ubuntu server or VPS + `deploy/install.sh` | Recommended. Oracle Cloud *Always Free* (Ampere A1) works; see `PUBLIC-DEMO.md` |
| Docker (`docker compose up -d`) | Any host that runs Docker containers with a disk |
| Your laptop + `start-with-cloudflare.bat` | For a demo; the address changes each time |

If you want a Vercel address anyway, it can host a small static page that links to the real EDUWatch server and the app download.
