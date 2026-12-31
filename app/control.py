"""
Control center (instructor) — central controls for the instructor's own classes.

  Live         live meetings: start/stop monitoring, camera and microphone permissions, audio analysis,
               classroom-camera and recording status, links to join and monitor
  Settings     per team: monitoring (and 'only during class times'), YOLOv8 on/off + confidence,
               camera/microphone permissions, audio analysis + sensitivity + teacher/student/noise
               switches, recording retention, baseline matrix and index weights
  People       students of each team: face registration, attendance, last seen (add/remove on the team page)
  System       models loaded, workers, live meetings, storage, database, recent errors
  Audit log    every control action of this instructor (also logged: recordings, members, schedules)
"""
import os
import shutil
from pathlib import Path
import time

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from . import classroom, db, teamsettings
from .security import role_required, uid

bp = Blueprint('control', __name__)
_started_at = time.time()


def _team(team_id):
    t = db.one('SELECT * FROM teams WHERE team_id = %s AND owner_id = %s', (team_id, uid()))
    if not t:
        abort(404)
    return t


def system_status():
    from . import realtime, roomcam, vision
    app = current_app
    det, faces = vision.detector(), vision.faces()
    rec_dir = app.config['RECORDINGS_DIR']
    rec_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(rec_dir)
    rec_bytes = sum(f.stat().st_size for f in rec_dir.rglob('*') if f.is_file())
    db_size = db.one("""SELECT ROUND(SUM(data_length + index_length) / 1024 / 1024, 1) AS mb FROM information_schema.TABLES
                        WHERE table_schema = DATABASE()""")
    try:
        import mediapipe  # noqa: F401
        mesh = True
    except Exception:  # noqa: BLE001
        mesh = False
    with realtime._lock:
        live_rooms = len(realtime._participants)
        sockets = len(realtime._clients)
        monitors = len(realtime._monitors)
        busy = len(realtime._busy)
    from . import maintenance, recordings
    ffmpeg = recordings.ffmpeg_path()
    return {
        'models': [
            {'name': 'Face detection', 'value': faces.detector_name if faces else 'not loaded', 'ok': bool(faces and faces.has_yunet)},
            {'name': 'Face recognition (SFace)', 'value': 'loaded' if faces and faces.has_sface else 'missing — LBPH fallback',
             'ok': bool(faces and faces.has_sface)},
            {'name': 'Face Mesh (MediaPipe)', 'value': 'installed' if mesh else 'missing', 'ok': mesh},
            {'name': 'YOLOv8 objects', 'value': (f'{det.backend} · confidence {det.conf}' if det and det.ready
                                                 else (det.reason if det else 'disabled (DISABLE_YOLO)')), 'ok': bool(det and det.ready)},
            {'name': 'Recording repair', 'value': ('FFmpeg · ' + Path(ffmpeg).name) if ffmpeg else 'built-in (adds the length; install FFmpeg for faster seeking)',
             'ok': True},
        ],
        'workers': app.config['ANALYSIS_WORKERS'], 'busy': busy, 'monitors': monitors, 'sockets': sockets,
        'live_meetings': live_rooms, 'room_cameras': len(roomcam._rooms),
        'disk_free_gb': round(usage.free / 1024 ** 3, 1), 'disk_total_gb': round(usage.total / 1024 ** 3, 1),
        'recordings_mb': round(rec_bytes / 1024 ** 2, 1), 'db_mb': db_size['mb'] if db_size else None,
        'uptime_min': int((time.time() - _started_at) / 60), 'pid': os.getpid(),
        'errors': maintenance.recent_errors(app),
    }


@bp.get('/control')
@role_required('instructor')
def index():
    tab = request.args.get('tab', 'live')
    teams = db.query('SELECT * FROM teams WHERE owner_id = %s ORDER BY name', (uid(),))
    ctx = {'tab': tab, 'teams': teams}
    if tab == 'settings':
        team_id = request.args.get('team', type=int) or (teams[0]['team_id'] if teams else None)
        ctx['team'] = _team(team_id) if team_id else None
        ctx['st'] = teamsettings.get(team_id) if team_id else None
    elif tab == 'people':
        ctx['people'] = db.query("""
            SELECT t.team_id, t.name AS team_name, u.user_id, u.name, u.email, u.last_seen, st.roll_no, st.face_registered,
                   (SELECT ROUND(AVG(a.attendance_percentage),1) FROM attendance a JOIN sessions s ON s.session_id = a.session_id
                     WHERE a.student_id = u.user_id AND s.team_id = t.team_id) AS attendance
              FROM teams t JOIN team_members tm ON tm.team_id = t.team_id AND tm.role = 'member'
              JOIN users u ON u.user_id = tm.user_id JOIN students st ON st.student_id = u.user_id
             WHERE t.owner_id = %s ORDER BY t.name, st.roll_no""", (uid(),))
    elif tab == 'system':
        ctx['sys'] = system_status()
    elif tab == 'audit':
        ctx['audit'] = teamsettings.audit_for(uid())
    else:
        ctx['tab'] = 'live'
        from . import realtime, roomcam
        live = db.query("""SELECT s.*, t.name AS team_name, t.color, t.team_id FROM sessions s JOIN teams t ON t.team_id = s.team_id
                           WHERE t.owner_id = %s AND s.status = 'live' ORDER BY s.start_time DESC""", (uid(),))
        for s in live:
            s['online'] = realtime.participant_count(s['session_id'])
            s['settings'] = classroom.settings_for(s['session_id'])
            s['room_cams'] = len(roomcam.room_sids(s['session_id']))
            rec = db.one("SELECT recording_id, status FROM recordings WHERE session_id = %s AND status IN ('recording','paused') LIMIT 1",
                         (s['session_id'],))
            s['recording'] = rec
        ctx['live'] = live
    return render_template('control/index.html', **ctx)


@bp.post('/control/team/<int:team_id>/settings')
@role_required('instructor')
def save_team(team_id):
    _team(team_id)
    form = request.form.to_dict()
    for k in teamsettings.BOOLS:                     # unchecked checkboxes are not sent
        form.setdefault(k, '0')
    errors = teamsettings.update(team_id, form, uid())
    if errors and errors != ['Nothing to change.']:
        for e in errors:
            flash(e, 'error')
    else:
        classroom.refresh_team_settings(team_id)
        flash('Settings saved. Live meetings of this classroom use them now; new meetings start with them.', 'success')
    return redirect(url_for('.index', tab='settings', team=team_id))


@bp.post('/control/session/<int:session_id>/settings')
@role_required('instructor')
def save_session(session_id):
    s = db.one("""SELECT s.session_id, s.status FROM sessions s JOIN teams t ON t.team_id = s.team_id
                  WHERE s.session_id = %s AND t.owner_id = %s""", (session_id, uid()))
    if not s:
        abort(404)
    if s['status'] != 'live':
        flash('That meeting is not live any more.', 'error')
        return redirect(url_for('.index'))
    key = request.form.get('key')
    if key not in ('monitoring', 'allowCam', 'allowMic', 'audio', 'allowShare', 'nudges', 'allowRecord', 'peerVideo'):
        abort(400)
    cur = classroom.settings_for(session_id)
    from flask import session as fs
    classroom.apply_settings(session_id, {key: not cur[key]}, uid(), fs.get('name', 'Instructor'))
    flash('Meeting updated for everyone.', 'success')
    return redirect(url_for('.index'))


# ============================================================================ object detection test
@bp.get('/control/detect-test')
@role_required('instructor')
def detect_test():
    from . import vision
    det = vision.detector()
    return render_template('control/detect_test.html', ready=bool(det and det.ready),
                           model=getattr(det, 'model_name', None) if det else None, reason=det.reason if det else 'disabled',
                           conf=current_app.config['YOLO_CONFIDENCE'], phone=current_app.config['YOLO_PHONE_CONFIDENCE'])


@bp.post('/control/detect-test')
@role_required('instructor')
def detect_test_run():
    """Run YOLOv8 on one picture and return the detections drawn on it (nothing is stored)."""
    import base64
    import cv2
    import numpy as np
    from flask import jsonify
    from . import vision
    det = vision.detector()
    if not det or not det.ready:
        return jsonify(ok=False, error='YOLOv8 is not loaded on the server.'), 409
    up = request.files.get('image')
    data = up.read() if up else b''
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
    if img is None:
        return jsonify(ok=False, error='Send a JPEG or PNG picture.'), 400
    if img.shape[1] > 1280:
        s = 1280 / img.shape[1]
        img = cv2.resize(img, (1280, int(img.shape[0] * s)))
    try:
        conf = min(0.95, max(0.05, float(request.form.get('conf', current_app.config['YOLO_CONFIDENCE']))))
        phone = min(0.95, max(0.05, float(request.form.get('phone', current_app.config['YOLO_PHONE_CONFIDENCE']))))
    except ValueError:
        return jsonify(ok=False, error='Confidence must be a number.'), 400
    t0 = time.time()
    found = det.detect(img, conf=conf, classes=None, class_conf={'cell phone': phone})
    ms = int((time.time() - t0) * 1000)
    colours = {'cell phone': (60, 60, 230), 'book': (40, 160, 240), 'laptop': (200, 120, 40), 'person': (90, 180, 60)}
    thick = max(2, img.shape[1] // 400)
    for o in found:
        x, y, w, h = o['bbox']
        col = colours.get(o['name'], (180, 180, 180))
        cv2.rectangle(img, (x, y), (x + w, y + h), col, thick)
        label = f"{o['name']} {int(o['confidence'] * 100)}%"
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
        cv2.rectangle(img, (x, max(0, y - th - 8)), (x + tw + 6, y), col, -1)
        cv2.putText(img, label, (x + 3, max(th + 2, y - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
    ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return jsonify(ok=True, ms=ms, model=getattr(det, 'model_name', ''), detections=found,
                   image='data:image/jpeg;base64,' + base64.b64encode(buf.tobytes()).decode())
