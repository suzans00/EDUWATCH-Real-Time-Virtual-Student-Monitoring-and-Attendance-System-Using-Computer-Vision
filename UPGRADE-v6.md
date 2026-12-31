# EDUWatch v6 — upgrade report

The existing EDUWatch v5 code was upgraded in place. The frontend design, pages, routing, authentication, APIs and
database are kept. New features were added inside the existing interface, and existing data is preserved by automatic
migrations.

## 1. Audit of the existing project (phase 1)

**Architecture found**
- Flask 3 + Flask-SocketIO (threading) application, PyMySQL with MySQL/MariaDB, automatic start-up migrations.
- React (UMD + htm) meeting app, with peer-to-peer WebRTC and the EDUWatch relay.
- Vision engine: YuNet + SFace, MediaPipe Face Mesh, per-student calibration, 3-s windows and hysteresis.
- Insights: per-meeting report, CSV/PDF export. Linux server installer with nginx and Let's Encrypt.

**Working:** all 31 existing tests passed; a browser walkthrough of meetings, relay, whiteboard, polls, sharing and reports had no errors.

**Problems and weaknesses found (all fixed in v6)**

| # | Finding | Fix |
|---|---|---|
| 1 | YOLOv8 needed PyTorch (~700 MB, `requirements-yolo.txt`), so object detection was normally **off** on Windows. Its confidence was hard-coded (0.45). | YOLOv8n exported to ONNX and run by OpenCV DNN (`models/yolov8n.onnx`). Same detections as Ultralytics in tests. Thread-safe, confidence configurable per class. |
| 2 | When a student left while a frame was being analysed, MediaPipe was closed under the running analysis (`_graph is None` exception in the log). | Each student monitor now has a lock; `close()` waits for the frame in progress. |
| 3 | An empty directory setting in `.env` (e.g. `UPLOAD_DIR=`) pointed at the current folder. | Empty values fall back to the defaults. |
| 4 | `reports.type` ENUM could not store new report types. | Migration widens the ENUM; existing rows are kept. |
| 5 | Logs went only to the console; no error history. | Rotating `logs/eduwatch.log` and `logs/errors.log`; recent errors shown in the Control center. |
| 6 | No database health check, cleanup or backup on Windows. | `python manage.py db-check / db-fix / backup` (`app/dbtools.py`). |
| 7 | Missing composite indexes for student-history and timeline queries. | `idx_engagement_student_time`, `idx_engagement_session_time`, `idx_alert_session_student`, `idx_mm_user`. |
| 8 | Engagement records had no movement, decision confidence or source. | New columns `movement`, `confidence`, `source` (device / room). |
| 9 | Meeting controls existed only inside the meeting, with no record of who changed what. | Control center plus `audit_log` for settings, members, schedules and recordings. |
| 10 | Missing features: audio analysis, recording, classroom (room) camera, cross-meeting analytics, baselines, filtered PDF reports, Docker. | Added (section 2). |

## 2. What was added, mapped to the existing structure

| Requirement | Where |
|---|---|
| 1. YOLOv8 detection and distraction matrix | `app/vision/objects.py` (ONNX); `app/vision/engine.py` (confidence per window, movement, objects as events); `app/vision/room.py` (people, IoU tracking, attentive/distracted/unknown per person, 2-window confirmation); `app/roomcam.py`; live dashboard in the meeting Monitor panel; distraction matrix in `app/activity.py` |
| 2. Administrative control | `app/control.py`, `app/templates/control/index.html`, `app/teamsettings.py` (per-class settings, validation, audit log). Per your choice, **instructors control their own classes** (no separate admin role). |
| 3. Teacher/student sound distinction | `app/static/js/audiometer.js` (voice-activity detection in the browser: level, speech band, spectral flatness, hang-over); `app/audio.py` (attribution by device, room-microphone student speech, noise and silence events, live speaking split) |
| 4. Recording | `app/static/js/recorder.js` (composited stage + mixed audio, 4-s pieces, retry); `app/recordings.py` (start/pause/resume/stop, ordered chunks, size limit, storage errors, history, secure playback with seeking, download, sharing, retention, interrupted detection, FFmpeg duration repair) |
| 5. Student activity matrix | `app/activity.py` + `app/templates/insights/activity.html`: student, daily, weekly, classroom and history (trend) views, with heatmaps; *Observed* vs *AI estimate* columns are labelled |
| 6. Baseline vs actual | `activity.baseline_compare`: configurable baseline and weights per class; deviation and history comparison; transparent index formula shown on the page and in the PDFs |
| 7. Database clean-up and PDF export | `app/dbtools.py`, `manage.py`, migration indexes; `app/pdfreports.py` (classroom, student and teacher reports with headers, footers, tables, heatmaps, charts and filters) |
| 8. Deployment | `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `DEPLOYMENT.md`, `app/maintenance.py` (background housekeeping, logging); `deploy/*.sh` updated for recordings, logs and backups |

## 3. Files

**Modified:**
- Settings and data: `.env.example`, `.gitignore`, `config.py`, `database/eduwatch.sql` (v6 tables appended)
- Backend: `app/__init__.py`, `app/classroom.py`, `app/insights.py`, `app/migrate.py`, `app/realtime.py`, `app/services.py`, `app/teams.py`
- Vision: `app/vision/__init__.py`, `app/vision/engine.py`, `app/vision/objects.py`
- Frontend: `app/static/css/app.css`, `app/static/img/icons.svg`, `app/static/js/common.js`, `app/static/js/meeting.js`, `app/static/js/relay.js`
- Templates: `app/templates/app.html`, `app/templates/insights/index.html`, `app/templates/meetings/meet.html`
- Deployment and tests: `deploy/install.sh`, `deploy/update.sh`, `deploy/backup.sh`, `tests/conftest.py`
- Also `requirements-yolo.txt` (now optional) and `README.md`

**New:**
- Backend: `app/activity.py`, `app/audio.py`, `app/control.py`, `app/dbtools.py`, `app/maintenance.py`, `app/pdfreports.py`, `app/recordings.py`, `app/roomcam.py`, `app/teamsettings.py`, `app/vision/room.py`
- Frontend: `app/static/js/audiometer.js`, `app/static/js/recorder.js`, `app/static/js/bars.js`
- Templates: `app/templates/control/index.html`, `app/templates/insights/activity.html`, `app/templates/insights/reports.html`, `app/templates/recordings/index.html`, `app/templates/recordings/view.html`
- Model: `models/yolov8n.onnx`
- Tools and deployment: `manage.py`, `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `DEPLOYMENT.md`, `UPGRADE-v6.md`
- Tests: `tests/test_v6.py`, `tests/fixtures/bus.jpg` (Ultralytics sample image, AGPL-3.0)

**New database objects** (added automatically; nothing is removed or renamed):
- Tables: `team_settings`, `activity_events`, `audio_stats`, `room_summaries`, `room_observations`, `recordings`, `audit_log`
- Columns:
  - `sessions.monitoring_enabled`, `sessions.allow_student_cam`, `sessions.allow_student_mic`, `sessions.audio_analysis`
  - `engagement_records.movement`, `engagement_records.confidence`, `engagement_records.source`
- Four indexes, and a wider `reports.type` ENUM

## 4. Migration instructions

1. Back up first, with either of these:
   - `python manage.py backup` (with the new code), or
   - phpMyAdmin → *Export*
2. Replace the program files with v6. Keep your `.env`, `dataset/`, `uploads/`, `reports/` and `models/trainer.yml`.
3. With the virtual environment active, run `pip install -r requirements.txt` (no new packages are required).
4. Start EDUWatch (`python run.py`). The database is upgraded automatically.
   - **Do not import `eduwatch.sql` again.** It recreates the database empty.
5. Optional: run `python manage.py db-check`.

## 5. Testing results

**Automated tests: `pytest` → 45 passed.** These are the 31 existing tests, with no regressions, plus 14 new ones. The new tests cover:
- YOLOv8 ONNX detection against Ultralytics' own results, and the confidence and class filters
- the room tracker: stable track numbers, hysteresis, head-turn ratio
- Control center settings, validation, permissions and audit log
- live controls: monitoring pause, microphone/camera switches
- audio attribution: teacher / student / room, plus validation, team switches and noise events
- classroom-camera frames over Socket.IO reaching the instructor and the database
- a student refused as classroom camera
- recording:
  - ordered chunks, duplicates and gaps
  - pause / resume / stop and retention date
  - byte-range seeking
  - access before and after sharing, outsiders refused
  - audit entries, deletion
- recording interruption and expiry, and the size limit
- activity matrices, distraction matrix and baseline formula, checked against seeded records
- the three PDF reports
- database check / fix / backup

**Browser walkthrough** (Chrome, simulated cameras and microphones; classroom camera fed a street photo):
- Control-center settings saved; a meeting started with an instructor, two students and a classroom-camera device.
- The classroom camera detected 3 people (2 attentive, 1 unknown); the instructor's panel showed the live view with boxes and names.
- Audio statistics arrived from every device: the student's speech after unmuting, the other student counted as muted, room-microphone speech.
- Recording: 5 pieces, 0.56 MB, 16 s, VP9 + Opus at 1280×720. The students saw the indicator. After the FFmpeg repair the file reports its 15.7 s duration.
- Turning student microphones off in the Control center disabled the student's microphone button immediately.
- Activity, distraction matrix, classroom, baseline, recordings, player, system status, audit log and reports pages all rendered. No console errors.
- A backup restored into an empty database gave identical row counts. A fresh import of `eduwatch.sql` creates all 32 tables.

**Not run here:** the Docker image could not be built in my workspace (Docker Hub is blocked there). `docker compose config` validates the file, and the same install steps are exercised by the tested Linux installer.

## 5b. Phone detection fix (v6.1)

**Problem reported:** phones were not detected.

**Measurement:** on the 8 labelled phones in Ultralytics' COCO128 sample set (5 photos), the original setting found none:
YOLOv8n, confidence 0.45, students sending 320 px frames.

| Setting | Phones found | False alarms |
|---|---|---|
| YOLOv8n, 0.45, 320 px frames (old) | 0 / 8 | 0 |
| YOLOv8n, 0.25, 640 px + zoom tiles | 2 / 8 | 2 |
| YOLOv8s, 0.45, 320 px frames | 2 / 8 | 0 |
| **YOLOv8s, 640 px frames (new)** | **4 / 8** | 1 |
| YOLOv8s, 0.25, 320 px + zoom tiles | 5 / 8 | 5 (too many) |

On the full-size photos, the old setting found a phone in 0 of the 5; the new one finds phones in 4 of the 5.

**Changes:**
- **YOLOv8s** is now the default (`models/yolov8s.onnx`). Set `YOLO_MODEL=yolov8n.pt` on slow computers.
- Every 2 seconds each student's browser sends one sharp **640×480** frame for object detection. Normal frames stay at 320×240.
- Phones have their own **confidence threshold** (0.35, per class in the Control center).
- A phone must be seen in **2 of the last 3 checks**, or once at 60 % or more, before a student is marked distracted.
- New page: **Control center → Test object detection**, to check with your own webcam or a photo.

**Cost:** YOLOv8s takes about 355 ms per 640-px frame on a 2-core test machine (YOLOv8n: about 140 ms). It runs once every 2 s per student.

## 6. Known limitations

- **Voice:** speakers are identified by **which device** measured the sound, not by their voice. In a physical room with one microphone, student speech is counted only while the instructor's own device hears no speech, so the instructor needs their own device with the microphone on. There is no speaker diarization or voice-profile identification.
- **Classroom camera:**
  - Attention comes from head direction (5 face landmarks). People far away, turned away or hidden are *unknown*.
  - Recognising students needs registered faces and a fairly frontal view.
  - The tracker is IoU-based, so track numbers can swap when people cross.
- **Phones:** detection needs the phone visible to the camera and not too small. A phone held below the desk, or covered by the hand, cannot be seen. COCO-trained YOLO finds about half of the phones in ordinary photos; a model fine-tuned on webcam pictures of phones would do better.
- **Recording:**
  - It needs the instructor's meeting window to stay open, on desktop Chrome, Edge or Firefox.
  - It is hidden when LiveKit mode is used, and there is one recording per meeting at a time.
- **Controls:** they are per instructor for their own classes (as chosen). There is no separate system administrator role or co-teacher permissions.
- **Accuracy:** no accuracy figures are claimed. They must be measured with labelled sessions (see the report's evaluation method).
- **Scale:** the built-in Werkzeug/threading server suits a class of about 60 on a 4-core server. Larger deployments need more cores or a dedicated media server (SFU).

## 7. Remaining improvements

- Measured accuracy evaluation with volunteers, and threshold tuning from it.
- An optional system-administrator role and co-teacher permissions.
- Face Mesh on each person in the classroom camera, for eye-closure detection in rooms.
- Speaker diarization for single-microphone rooms (with consent).
- An SFU or TURN option for very large classes, and adaptive relay bitrate.
- Scheduled automatic database backups from the Control center.

---

## v6.2 — simpler for teachers, Recordings fix, student table

Nothing was removed and the existing pages keep their design. The database needs no changes.

### What changed
| Area | Change | Files |
|---|---|---|
| Front page | The first page is now a simple choice: **I am a teacher** / **I am a student** (sign in or create an account), a **class code** box, and three steps explaining how a class works. The earlier long description page is kept at **/about** ("About EDUWatch"). | `templates/index.html`, `templates/about.html`, `main.py` (`/about`, `/join?code=`), `app.css` |
| Sign-in page | Says **Teacher sign in** or **Student sign in**, asks for the right thing (email, or roll number), links to the matching sign-up page and back. | `templates/auth/login.html`, `register.html` |
| Meeting | New **Students** button (opens by itself for the teacher): a table of every student in the class: No., name, roll no., joined time, time seen on camera, camera on/off, mic on/off, attention, state ("Face not seen", "Left", "Not joined"…). Filters: All / In class / Not here. **Download list** saves it as CSV. **Copy invite link** is right there. The Class monitor and People panels are unchanged. | `static/js/meeting.js`, `services.py` (adds `joinedAt`, `presentSeconds`), `app.css` |
| Recordings | A wrong date in the filter no longer crashes the page. A recording whose video file was moved or deleted now says so instead of failing. Download names are safe on Windows. | `recordings.py`, `templates/recordings/*.html` |
| Errors | Any server error now shows a plain page that says the details are in `logs/errors.log`, instead of "Internal Server Error". | `__init__.py` |
| Calendar | Students clicking a finished class went to the teacher's report (Forbidden). They now go to the class page. | `calendar_.py` |

### Checked
* `pytest` → **52 passed** (45 earlier + 7 new in `tests/test_v62.py`).
* Tested on **MariaDB** (the database in XAMPP) after upgrading a v5 database, and on MySQL 8: recording, saving, playing and sharing work; Recordings pages open for teacher and student.
* Browser crawl of 160 pages as teacher and 160 as student (and the public pages), over HTTP and HTTPS: no server errors and no browser console errors.

### If the Recordings page still shows an error on your computer
Open `logs/errors.log` in the EDUWatch folder and send the last 30 lines — they name the exact cause.

---

## v6.3: desktop app and public demo

| Area | Change | Files |
|---|---|---|
| Download page | `/download` lists the desktop app files placed in the `downloads/` folder (Windows installer, Windows portable, and Linux/macOS if present) and serves them. The front page has a **Get the desktop app** button. Phones and Macs are told to use the browser. | `main.py`, `templates/download.html`, `templates/index.html`, `config.py` (`DOWNLOADS_DIR`), `app.css`, `downloads/README.txt` |
| Invite card | Adds **Open in the app** (an `eduwatch://` link) and **Get the app**. These are hidden when the page is already open in the app. | `templates/teams/team.html` |
| Guide | `PUBLIC-DEMO.md`: how to show EDUWatch to people on different networks, either from a laptop with a tunnel or from a permanent free server. | |

The desktop app itself is a separate project: `eduwatch-desktop` (see its README).

**Checked:**
* `pytest`: **55 passed** (3 new in `tests/test_v63.py`).
* Desktop app end-to-end over HTTPS against this server: a teacher hosts a class and a student joins from a pasted invite link. The Students table, camera, screen-share picker and shared screen were all seen by the teacher, with no errors.
* The download page served the real installer.

---

## v6.4: recordings fixed, project cleaned

**The recording problem:** browsers save recordings without their length. EDUWatch relied on FFmpeg to add it, and Windows doesn't include FFmpeg. So on a normal Windows PC, saved recordings showed **0:00 / ∞**, had no working time bar and could not be seeked. They looked broken although the video was saved.

| Change | Files |
|---|---|
| FFmpeg now comes with EDUWatch through `imageio-ffmpeg` (installed by `pip install -r requirements.txt`; the Windows package includes its own FFmpeg). | `requirements.txt`, `recordings.py` (`ffmpeg_path`) |
| If FFmpeg is missing or fails, EDUWatch writes the length into the WebM file itself (pure Python; checked after writing; the original is kept on any problem). This also works for recordings cut off mid-piece. | `app/webmfix.py`, `recordings.py` (`finalize_file`) |
| While the length is being added (a few seconds after **Stop rec.**), the recording page says *"being prepared"* instead of serving a file that is about to change. | `recordings.py`, `templates/recordings/view.html` |
| `python manage.py fix-recordings` repairs recordings saved earlier and corrects their stored length. | `manage.py`, `recordings.py` (`repair_all`) |
| Control → System status shows **Recording repair** (FFmpeg, or built-in). | `control.py` |
| Clean-up: unused imports removed. A check of every script, style and template found nothing unused. Code checkers report no errors (Python: pyflakes; JavaScript: `node --check`). | `audio.py`, `classroom.py`, `roomcam.py`, `pdfreports.py` |
| `DEPLOYMENT.md`: *Why not Vercel?* | |

**Checked:**
* `pytest`: **65 passed** (10 new in `tests/test_v64.py`, using a real Chrome recording as the test file).
* Chrome over HTTPS on MariaDB, with **no FFmpeg anywhere** on the machine: a teacher recorded a class with a student joined. Opened straight after Stop, the recording had its length (15.0 s) and jumping to 10 s worked.
* With FFmpeg present, the same test passed too.

**After installing, run once:** `pip install -r requirements.txt`, then `python manage.py fix-recordings`.

---

## v6.5
Student recording, one front page (the original landing page with sign-in and Meeting ID), the student table moved into Monitor, TURN with short-lived passwords (`install.sh --turn`), a dim-light correction for face recognition (measured), and the Vercel front door (`deploy/vercel`). Full details, tests and the deployment guide: **`REPORT-v6.5.md`**.
