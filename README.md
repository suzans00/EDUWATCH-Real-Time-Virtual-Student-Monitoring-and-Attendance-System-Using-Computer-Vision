# EDUWatch

**Real-Time Virtual Student Monitoring and Attendance System Using Computer Vision**

EDUWatch is a complete online classroom that runs on your own computer with XAMPP. **No third-party service or account is needed.** The instructor and students join from their own houses on phones, tablets or laptops, using EDUWatch's own address.

**Workspace (Teams-style layout):**
- Activity, Chat, Teams, Calendar, Assignments and Insights
- teams with channels, posts, files, members, a weekly schedule and an **attendance register**
- **sharing for students too**: files and photos in posts, private chat and meeting chat, plus a **Share** button with the class link and QR code

**Meetings:**
- gallery view, **screen sharing for everyone** (the instructor can switch it off for students)
- **whiteboard**, **live polls / quick quizzes**, raise hand, reactions and meeting chat
- *Mute all*, and *End for all* for the instructor

**Computer vision (from the report):**
- face-verified attendance
- Present / Distracted / Sleeping / Absent every 3 seconds
- alerts and **focus reminders**
- reports (CSV and PDF)

**New in v6:**
- **YOLOv8** phone/book/laptop/person detection built in (ONNX, no PyTorch), with a configurable confidence per class
- **Classroom camera**: one device filming a real classroom; YOLOv8 counts and tracks every person, and each one is marked attentive, distracted or unknown
- **Audio intelligence**: teacher and student speaking time, background noise and silence (only sound levels are sent, never audio)
- **Class recording** to the EDUWatch server, with pause/resume, history, secure playback and download, sharing with the class and automatic deletion after a retention period
- **Control center**: monitoring on/off, student camera and microphone permissions, AI and audio settings, class-time-only monitoring, system status and an **audit log**
- **Student activity matrix**, daily/weekly heatmaps, a classroom matrix, a **distraction matrix** and **baseline vs actual** with a transparent formula
- **PDF reports** for a classroom, a student or a teacher, filtered by dates
- `manage.py` database check/fix/backup, **Docker Compose** and rotating logs

| Part | Technology |
|---|---|
| Backend | Python 3.11, Flask, Flask-SocketIO |
| Database | MySQL / MariaDB via **XAMPP + phpMyAdmin**. Existing databases are upgraded automatically at start-up |
| Reaching EDUWatch | **Permanent address on a server** (`deploy/install.sh`: nginx + free Let's Encrypt certificate), or built-in HTTPS on port 5443 from your own computer |
| Live video | WebRTC directly between browsers. When that is blocked, the **EDUWatch Relay** carries video, audio and screens through EDUWatch itself |
| Face detection / recognition | YuNet + SFace (OpenCV DNN). Haar Cascade + LBPH as the report baseline |
| Behaviour | MediaPipe Face Mesh: eye aspect ratio, mouth aspect ratio, head pose, iris gaze, 25 % drift rule, per-student calibration |
| Frontend | ReactJS meeting app, Three.js 3D landing page |
| Objects | YOLOv8s (ONNX through OpenCV DNN — no PyTorch; YOLOv8n for slow PCs), own phone threshold, test page; classroom camera with person tracking |
| Audio | Web Audio voice-activity detection in each browser (speech / noise / silence) |
| Tests | Pytest, 71 tests |

---

## 1. One-time setup (Windows)

1. Install **XAMPP** (https://www.apachefriends.org) and **Python 3.11 64-bit** (https://www.python.org/downloads/release/python-3119/, tick **Add python.exe to PATH**).
2. Start **Apache** and **MySQL** in the XAMPP Control Panel.
3. In **http://localhost/phpmyadmin**, click **Import** → `database\eduwatch.sql` → **Import**.
   - If you already imported an earlier EDUWatch version, **don't import again**. EDUWatch adds the new tables itself when it starts, and your accounts and data stay.
4. Double-click **`setup.bat`**.
5. Right-click **`allow-firewall.bat`** → **Run as administrator** (once). This lets other devices through Windows Firewall.

## 2. Start EDUWatch

Double-click **`run.bat`** (or in VS Code: `.\venv\Scripts\Activate.ps1` then `python run.py`). It prints:
```
On this computer:          http://localhost:5000
Students / other devices:  https://192.168.0.108:5443
```
- **You** open http://localhost:5000.
- **Click "Invite"** (top right) to see the address and QR code for students.

## 3. How students join

### a) Same Wi-Fi or college network
Students open `https://<your-computer-IP>:5443`, or scan the QR code on the Invite page. That's all.

### b) From their own houses (internet)
This makes your computer reachable from the internet without any outside service.

1. Open your router's settings, usually `http://192.168.0.1` or `http://192.168.1.1`. The password is on the router sticker.
2. Find **Port Forwarding** (also called *Virtual Server* or *NAT*) and add:
   - external port **5443** (TCP)
   - internal IP = your computer's IP (shown on the Invite page)
   - internal port **5443**
3. On the router's status page, find the **WAN / Internet IP**.
4. Put it in `.env`: `PUBLIC_URL=https://<WAN-IP>:5443`. Restart EDUWatch.
5. The Invite page now shows the internet address and its QR code. Share that address.

**Check your WAN IP.** If it starts with `100.64`–`100.127`, `10.`, `172.16`–`172.31.` or `192.168.`, your provider shares one address between many customers (CGNAT), and port forwarding cannot work. Ask the provider for a **public IP**; many offer one for a small fee. A **static** public IP keeps the address the same every day.

If you can't get a public IP, put EDUWatch on a server instead (**section 10** — a permanent address like Teams). The optional `start-with-cloudflare.bat` is only a temporary fallback.

Keep the computer on and awake during class.

### The certificate warning (first visit only)
EDUWatch makes its own security certificate, so each browser asks once:
- **Chrome / Edge:** *Advanced* → *Continue*
- **iPhone Safari:** *Show Details* → *visit this website*

The connection is still encrypted. If you own a domain name, set `CERT_FILE` and `KEY_FILE` in `.env` to a real certificate and the warning disappears.

## 4. How video reaches every house (no TURN server, no LiveKit)

1. Browsers first try a **direct** WebRTC connection. This gives the best quality and doesn't load your computer.
2. If that doesn't connect within `P2P_TIMEOUT_SECONDS` (10 s), which is common with home routers and mobile data, both sides switch automatically to the **EDUWatch Relay**:
   - video as JPEG frames, audio as 16 kHz µ-law, carried over the same `https://…:5443` connection
   - affected tiles show **RELAY**, and the meeting bar shows *Direct + EDUWatch relay*
3. **Screen sharing** always goes through EDUWatch. Only changed frames are sent (up to 3 per second), so slides use very little bandwidth.

**Upload bandwidth of the EDUWatch computer** when everyone is relayed (`RELAY_QUALITY=medium`):
- about **0.6 Mbps per student watching you**
- about **0.3 Mbps per student camera** sent to you

| Class (all relayed) | Upload needed |
|---|---|
| 10 students | ≈ 6–8 Mbps |
| 30 students | ≈ 20–25 Mbps |
| 60 students | ≈ 40–50 Mbps |

Set `RELAY_QUALITY=low` to roughly halve this. Direct connections use none of it.

Students see the instructor and anything shared. Classmates appear as name tiles. Each student's camera goes only to the instructor, for monitoring and privacy.

## 5. Using it

**Instructor**
- **Teams → Create team**, then:
  - add students by roll number in **Members**
  - weekly times in **Schedule**
  - the **Attendance** tab is the register (P/L/A per meeting, face-verified ✓, CSV)
- **Meet now** or **Calendar → New meeting**.
- In a meeting:
  - **Whiteboard** opens a shared board: pen, highlighter, shapes, arrow, text, eraser, colours, undo, clear, download, *Save to team*
  - **Polls** for questions or quick quizzes (mark the right answer); results appear live
  - **People → Meeting options**: allow students to share or draw, focus reminders, Mute all
  - **Monitor**: each student's state, attention and alerts, plus a 🔔 button to send a reminder
- **End for all** → **Insights** has the report: attendance, attention timeline, alerts, poll results and the whiteboard, as CSV or PDF.

**Student**
- Sign up with your roll number, then **Face registration** (this also calibrates attention).
- Join a team with the room ID, or open the invite link.
- **Share with your class:**
  - the 📎 clip in a channel post attaches notes, photos or any file (photos show a preview)
  - the 📎 clip in **Chat** sends a file privately to one person
  - **Share** (top right of a team) copies the class link or shows its QR code; on phones it opens the phone's share menu (WhatsApp, Messenger…)
- In meetings:
  - raise hand, react, chat (with files and photos), answer polls
  - share your screen (if allowed) and draw on the whiteboard (if allowed)
  - your own status shows at the top left
  - a friendly reminder appears if you seem distracted for a while (`NUDGE_SECONDS`)

## 6. Settings (`.env`)
| Setting | Meaning |
|---|---|
| `HTTPS_ENABLED`, `HTTPS_PORT` | The address for other devices (default on, 5443) |
| `PUBLIC_URL` | The internet address (server domain, or WAN IP after port forwarding); used in invite links and QR codes |
| `CERT_FILE`, `KEY_FILE` | Optional real certificate |
| `MEDIA_MODE` | `auto` (direct, then relay), `relay` (always via EDUWatch), `p2p` (direct only) |
| `P2P_TIMEOUT_SECONDS`, `RELAY_QUALITY` | When to switch to the relay, and relay video quality (`low` / `medium` / `high`) |
| `STUN_URLS` | Public STUN helps direct connections (no account; no media passes through it). Leave empty to use only EDUWatch |
| `NUDGE_SECONDS` | Focus reminder after this many seconds distracted or sleeping (0 = off) |
| `ANALYSIS_FPS`, `ANALYSIS_WORKERS` | Monitoring frame rate. Use 1 fps for 40+ students on a 4-core laptop |
| `EAR_RATIO`, `YAW_THRESHOLD`, `GAZE_THRESHOLD`, `DRIFT_THRESHOLD`, `CONFIRM_WINDOWS` | Sensitivity of the attention rules |
| `LIVEKIT_*` | Optional. Leave empty to use EDUWatch's own video |

## 7. How monitoring decides
Every 3-second window is classified from about 6 frames:

| State | Rule |
|---|---|
| Absent | No face in most frames |
| Sleeping | Eye aspect ratio below 72 % of the student's own open-eye value in ≥ 60 % of frames (≥ 40 % while yawning) |
| Distracted | Head turned > 25° or tilted > 20°, eyes looking aside, face > 25 % off-centre, or a phone |
| Present | Otherwise |

- A new problem state must last 2 windows (6 s) before it is shown.
- Attendance % = the time the face was seen ÷ the meeting length.

## 8. Tests
```powershell
.\venv\Scripts\activate
pip install -r requirements-dev.txt
pytest -q
```
The 31 tests cover authentication, the vision models on real face photos, the full classroom flow, the relay, screen share, the whiteboard, polls, reminders, the register, student file sharing and the certificates. They use a separate `eduwatch_test` database.

## 9. Troubleshooting
| Problem | Fix |
|---|---|
| A phone on the same Wi-Fi can't open `https://…:5443` | Run `allow-firewall.bat` as administrator. Check the phone is on the same Wi-Fi (not mobile data) and the IP matches the Invite page |
| From home: the page doesn't open | Port forwarding is missing or wrong, the WAN IP is a CGNAT address (see 3b), or `PUBLIC_URL` is not set to the WAN IP |
| "Your connection isn't private" | Expected the first time: Advanced → Continue |
| The camera doesn't start | Use the `https://` address, not `http://IP:5000`, and allow the camera |
| A video tile shows **RELAY** | Normal: the direct connection was blocked, so EDUWatch carries the video |
| Relayed video is slow or choppy | `RELAY_QUALITY=low`, fewer students on video, or a faster upload connection |
| `Table … doesn't exist` | Import `database/eduwatch.sql` (first time only) |
| Port 5443 already in use | Set `HTTPS_PORT=5444` in `.env` and forward that port instead |

## 10. Permanent address like Teams (college server or VPS)

This gives EDUWatch **one fixed address**, for example `https://eduwatch.yourname.com.np`. It works from every house, on mobile data and on any device, with **no certificate warning**. Your laptop doesn't need to be on, and there's no tunnel or port forwarding.

**What you need**
1. **A Linux server with a public IP**, running Ubuntu 22.04/24.04 or Debian 12:
   - either your **college's server** (ask the IT section for a VM with a public IP, ports 80 and 443 open)
   - or a **VPS** from any hosting company (2 CPU / 4 GB RAM handles about 30 students; use 4 CPU / 8 GB for 60+)
2. **A domain name** (optional but recommended):
   - Nepali citizens can get a **free `.com.np` domain** at **register.com.np**. It must match your personal name (for example `yourname.com.np`) and needs a scan of your citizenship. Approval usually takes a few days.
   - Any bought domain works too.
   - In the domain's DNS settings, add an **A record**: `eduwatch` (or `@`) → your server's public IP.

**Install (one command)**
1. Copy the EDUWatch zip to the server (e.g. `scp eduwatch-v5.zip user@SERVER-IP:~`), then on the server:
   ```bash
   sudo apt install -y unzip && unzip eduwatch-v5.zip && cd eduwatch
   sudo bash deploy/install.sh --domain eduwatch.yourname.com.np --email you@example.com
   ```
2. Wait 5–10 minutes. It installs everything, creates the database, gets a free HTTPS certificate (renewed automatically) and starts EDUWatch as a service that restarts after every reboot.
3. Open **https://eduwatch.yourname.com.np**, register the instructor account, create teams, and share the link. That address never changes.

**No domain yet?** Run `sudo bash deploy/install.sh` without options. EDUWatch then runs at `https://SERVER-IP` with a one-time certificate warning. Later, run the command again with `--domain` to add the domain (your data is kept).

**Afterwards**
| Task | Command |
|---|---|
| Is it running? | `sudo systemctl status eduwatch` |
| Live log | `sudo journalctl -u eduwatch -f` |
| Install a newer EDUWatch (keeps data) | unzip the new version, then `sudo bash deploy/update.sh` inside it |
| Backup database, uploads and faces | `sudo bash /opt/eduwatch/deploy/backup.sh` (saved in `/var/backups/eduwatch`, kept 30 days) |
| Change settings | `sudo nano /opt/eduwatch/.env`, then `sudo systemctl restart eduwatch` |

On a server, video connects directly much more often (a public IP), and when the relay is needed the server's fast upload carries it easily.

## 11. New in v6 — how to use

**Control center** (left menu → *Control*, instructors)
- *Live meetings*: switch monitoring, student cameras, student microphones, audio analysis, student screen sharing and focus reminders on or off for everyone at once.
- *Class settings* (per class):
  - monitoring, and an option to analyse only during the weekly class times
  - YOLOv8 on/off and its confidence
  - camera and microphone permissions
  - audio analysis, sensitivity, and separate teacher / student / noise switches
  - how many days to keep recordings
  - the **baseline matrix** and index weights
- *System status* shows which AI models are loaded, workers, storage and recent errors. *Audit log* lists every control action.

**Classroom camera**
1. Open the meeting on a second device (signed in as the instructor) placed in the classroom.
2. Tick **Use this device as the classroom camera** in the lobby and press **Start classroom camera**.
3. In your own meeting window, the *Monitor* panel shows:
   - the live view, with a box around every person
   - the detected / attentive / distracted / unknown counts
   - each person's state, with their name when their registered face is recognised

**Recording**
- In a meeting, press **Record**, then **Pause/Resume** or **Stop rec.** Everyone sees a *Recording* indicator.
- Recordings appear under *Recordings*. Watch or download them, or share one with the class (students can then watch it).
- They are deleted automatically after the retention period.
- Keep the meeting window open while recording; if it closes, the part recorded so far is kept and marked *interrupted*.
- Saved recordings get their length (FFmpeg from `imageio-ffmpeg`, or EDUWatch's own repair), so players show it and can seek. `python manage.py fix-recordings` repairs older ones.

**Analytics and reports** (Insights)
- *Activity matrix*, with tabs: student matrix (observed vs AI estimate), daily, weekly, classroom (one row per meeting), distraction matrix (students × minutes) and baseline vs actual. There is a CSV export.
- *PDF reports*: classroom, student and teacher reports for any date range.

**Database tools** (in the project folder, with the virtual environment active)
```
python manage.py db-check     report problems
python manage.py db-fix       full backup first, then safe fixes
python manage.py backup       SQL backup into backups/ (import it in phpMyAdmin to restore)
```

**Docker**: see `DEPLOYMENT.md`. **Full details of the upgrade**: see `UPGRADE-v6.md`.

## Privacy
- Face photos and face prints stay on the EDUWatch computer or your own server.
- Students can delete theirs on the Face registration page.
- Students are told in the lobby that their camera is analysed. Only the instructor sees statuses.
- Relayed video and audio pass only through your EDUWatch computer.
