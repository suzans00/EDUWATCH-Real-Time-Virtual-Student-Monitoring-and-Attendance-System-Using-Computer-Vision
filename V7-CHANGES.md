# EDUWatch v7.0: UI theme, Classrooms, camera permissions, attendance and deployment

This version builds on v6.9. Nothing was rebuilt, and no working feature, vision model, sign-in or route was removed.
The stack is unchanged: Flask, Flask-SocketIO, MySQL/MariaDB, Jinja templates, React (UMD) and OpenCV.
There is no new dependency and no build step.

## 1. What changed

| Phase | Change |
|---|---|
| 1. UI | New colour scheme in `app.css`: navy `#14213D`, royal `#2563EB`, cyan `#06B6D4`, background `#F5F7FA`, text `#1E293B`, success `#16A34A`, warning `#F59E0B`, danger `#DC2626`. There are also tokens for "camera unavailable" (slate). The layout is unchanged. Cards and rows have soft hover effects. |
| 2. Wording | The interface says **Classrooms** instead of Teams, and **Students** instead of Members. Only the visible text changed: URLs (`/teams/...`), endpoints, table names and CSS classes are the same, so bookmarks and data still work. |
| 3. Camera permissions | During a monitored class, a student who taps the camera button gets a short form instead: the teacher must approve turning the camera off, and the student gives a reason. The teacher approves or rejects it, can revoke a granted permission, and can ask a student to turn the camera on. Each step is stored with a timestamp. |
| 4. Camera status | Each student has one camera status: Active, Off with permission (student request or teacher), Access requested, Permission denied, Disconnected, Reconnection required, or Network disconnected. It comes from MediaStreamTrack `ended`, `mute` and `unmute` events, from browser permission state, and from a 5-second heartbeat. If no report arrives for 15 seconds, the status becomes Disconnected. |
| 5. Attendance | Attendance % = verified present time ÷ class time × 100. Present is 75% or more, Partial 25–75%, Absent below 25%. Camera-off time with approval, camera-unavailable time and disconnected time are measured and stored on their own; none of them counts as verified presence. A student whose camera is unavailable is never scored as sleeping, distracted or absent by the vision pipeline. Frames are dropped and engagement shows "Unknown". |
| 6. Teacher dashboard | Live counts come from the server and nothing is hard-coded: enrolled, present, absent, camera unavailable, camera off (approved), sleeping, distracted, pending camera requests and average attendance. New table columns: Attendance, Camera, Permission (with Approve, Reject or Revoke), Engagement and Action (Request access, Remind). A collapsible "How attendance is calculated" matrix gives a worked example. |
| 7. Reports | The session report shows each student's time breakdown as a stacked bar, minutes for verified present, approved camera-off, unavailable and disconnected, the calculation matrix, and the camera permission history (audit trail). The attendance CSV and PDF report have the new columns. |
| 8. Notifications | The teacher gets a toast and an alert for every camera request, and toasts when a camera disconnects or reconnects. The student gets toasts for approved, rejected and revoked, and a card when the teacher needs the camera on. The student never sees other students' requests or any monitoring result. |
| 9. Deployment | Docker: the app has a health check on `/health` (which tests the database too), `restart: unless-stopped` and log rotation on both services. There is a sign-in limit per IP address as well as the existing limit per account. New `.env.example` settings use placeholders only. |
| 10. Privacy | A camera-use notice is shown in the lobby before a student joins. Every camera request and decision is kept as an audit trail. Camera status history is deleted after `CAMERA_LOG_RETENTION_DAYS` (default 365; 0 keeps it). |

**What a browser can and cannot do:** a web page cannot physically stop a person from covering the camera, unplugging it, closing the tab or blocking it in the browser. EDUWatch therefore does not claim to prevent this. It **detects** the change within a few seconds, **records** it, **alerts** the teacher, and **asks** the student to reconnect. Inside the app, the camera button cannot turn the camera off without the teacher's approval. EDUWatch still never turns a student's camera or microphone **on** for them: the student always taps "Turn on" (this rule dates from v6.6).

## 2. Database migration

The migration runs by itself at start-up (`app/migrate.py`). It only **adds** things and never deletes or rewrites data. It was tested on MySQL 8 and MariaDB 10.11, and it uses the same SQL that XAMPP's MariaDB 10.4 accepts.

* **New table `camera_permission_requests`** has request_id, session_id, team_id, student_id, teacher_id, request_type (`camera_off` / `camera_on` / `teacher_request`), reason, status (`pending` / `approved` / `rejected` / `revoked` / `cancelled` / `sent`), requested_at and reviewed_at. It has foreign keys to sessions, teams and users, and indexes on (session_id, student_id) and on status.
* **New table `camera_status_logs`** has log_id, session_id, team_id, student_id, camera_status, started_at, ended_at and duration_seconds. It has foreign keys and an index on (session_id, student_id).
* **New columns** on `attendance`: approved_off_seconds, unavailable_seconds and disconnected_seconds (default 0). They are filled when a class ends.
* **Widened enum:** `alerts.type` gains `camera_unavailable` and `camera_request`.
* A new install gets the same schema from `database/eduwatch.sql`.

Back up before upgrading. The Control center's Backup button or `python manage.py backup` both work. Then copy the new files over the old ones and keep your `.env`. Start EDUWatch, and the migration runs.

## 3. Real-time API (Socket.IO events)

The server enforces every teacher action. It checks that the caller is the **owner of the class** (`c['owner']`), so hiding buttons is not the only protection.

| Event (client → server) | Who | Data | Reply |
|---|---|---|---|
| `cam_report` | student | `{track: 'live'\|'ended'\|'muted'\|'none', denied: bool}` | none (heartbeat every 5 s and on each track event) |
| `cam_request` | student | `{type: 'camera_off'\|'camera_on', reason}`; a reason of 3+ characters is required to turn the camera off | `{ok, id}` or `{ok: false, error}`; one pending request at a time |
| `cam_decide` | class owner | `{requestId, approve: bool}` | `{ok}`; a request can be answered once |
| `cam_revoke` | class owner | `{userId}` | `{ok, revoked}`; revokes a granted permission and/or asks the student to turn the camera on |

| Event (server → client) | To | Data |
|---|---|---|
| `camera_request` | `monitor:<session>` (owner only) | `{id, userId, name, type, reason, at}` |
| `camera_update` | `monitor:<session>` | `{userId, status, label}` |
| `camera_self` | the student | `{status, label, grant, locked, pending}` |
| `camera_decision` | the student | `{type, approved, at}` |
| `camera_required` | the student | `{message}` |

HTTP: `GET /api/meetings/<id>/dashboard` (class owner only) now has `live` (the counts above) and, per student, `camera`, `cameraLabel`, `engagement`, `grant`, `request`, `approvedOffSeconds`, `unavailableSeconds`, `disconnectedSeconds` and `attendanceLivePct`.

## 4. Deployment

* **XAMPP (Windows):** same as before: `setup.bat`, then `run.bat`. New settings in `.env` are optional; their defaults are in `.env.example`.
* **Docker:** `copy .env.example .env`, set `SECRET_KEY`, `DB_PASSWORD` and `DB_ROOT_PASSWORD`, then run `docker compose up -d --build`. Run `docker compose ps` and wait for both services to show *healthy*. Data lives in named volumes (database, uploads, recordings, reports, logs, backups, certs), so it survives rebuilds.
* **New settings:** `RECONNECT_GRACE_SECONDS` (30), `CAMERA_LOG_RETENTION_DAYS` (365), `LOGIN_IP_FAIL_LIMIT` (50).
* No password, key or credential is in the code or in `.env.example`. Never commit `.env`.

## 5. Tests

* **Automated:** `python -m pytest -q tests/` gives **90 passed**: the 81 from v6.9 plus 9 new ones in `tests/test_v70.py`. The new tests cover:
  * a reason is required;
  * only one pending request at a time;
  * other students never receive a request;
  * only the class owner can approve, reject or revoke;
  * a request can be answered only once;
  * approved camera-off is shown as "off granted", not as unavailable;
  * revoking asks for the camera and records 'revoked' and 'sent';
  * turning the camera off without permission gives a camera_unavailable alert and never sleeping, distracted or absent, and engagement is "unknown";
  * a stale heartbeat becomes "disconnected";
  * live dashboard counts;
  * camera time is stored on the attendance row when a class ends, approved-off time is not verified presence, and no status row is left open;
  * the report page and CSV show the new columns and the history;
  * retention removes old camera status rows;
  * the interface says Classrooms.
* **Migration:** checked on a copy of the v6.9 MariaDB 10.11 database. The tables and columns were added and the existing users and classes were kept.
* **Browser walk (Chrome with a fake camera; one teacher and one student):**
  * the student's camera button opens the request form;
  * the teacher sees the request with its reason and time, and a toast;
  * Approve turns the student's camera off, and their status shows "Camera off – permission granted";
  * the teacher's table shows "Camera off allowed" with Revoke, and the counts update;
  * Revoke shows the student "Your teacher needs your camera on" with a Turn on button (nothing is switched on without the tap);
  * the report shows the breakdown, matrix and history;
  * the PDF shows the new columns.
* **Not tested here:** real phones on mobile data, a real classroom, Docker on Windows, and XAMPP's MariaDB 10.4 itself (the SQL is compatible, but test it on your machine before relying on it).

## 6. Files

**New:** `app/camera.py`, `tests/test_v70.py`, `V7-CHANGES.md`.

**Modified:**
* Python: `app/migrate.py`, `app/realtime.py`, `app/services.py`, `app/reports.py`, `app/auth.py`, `config.py`. Interface text only: `app/__init__.py`, `app/teams.py`, `app/meetings.py`, `app/control.py`, `app/assignments.py`, `app/dbtools.py`.
* Frontend: `app/static/js/meeting.js`, `app/static/css/app.css`.
* Templates: `app.html`, `index.html`, `teams/index.html`, `teams/team.html`, `assignments/index.html`, `assignments/view.html`, `calendar/index.html`, `chat/index.html`, `control/index.html`, `insights/index.html`, `insights/session.html`, `shell/activity.html`, `shell/search.html`.
* Other: `database/eduwatch.sql`, `docker-compose.yml`, `.env.example`, `tests/test_v69.py` (the camera-off test now allows the new camera alert).
