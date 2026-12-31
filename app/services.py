"""
Shared logic for teams, meetings, attendance, engagement and alerts.
Mirrors the DFD level-1 processes (Manage Class Schedule, Live Session,
Behavioural Analysis, Attendance, Alerts, Reports).
"""
import json
import secrets
import string

from flask import current_app

from . import db

ROOM_ALPHABET = ''.join(c for c in string.ascii_uppercase + string.digits if c not in 'O0I1')
TEAM_COLORS = ['#1d5fbf', '#0f7b6c', '#8a3ffc', '#c2410c', '#b4235a', '#0e7490', '#4d7c0f', '#6d28d9']


# ---------------------------------------------------------------------
# Teams (classrooms)
# ---------------------------------------------------------------------
def new_code():
    for _ in range(30):
        code = 'EW-' + ''.join(secrets.choice(ROOM_ALPHABET) for _ in range(5))
        if not db.one('SELECT 1 FROM teams WHERE code = %s', (code,)):
            return code
    raise RuntimeError('could not allocate a room ID')


def create_team(owner_id, name, description=None):
    code = new_code()
    color = TEAM_COLORS[secrets.randbelow(len(TEAM_COLORS))]
    tid = db.execute('INSERT INTO teams (owner_id, name, description, code, color) VALUES (%s,%s,%s,%s,%s)',
                     (owner_id, name, description, code, color))
    db.execute("INSERT INTO team_members (team_id, user_id, role) VALUES (%s,%s,'owner')", (tid, owner_id))
    db.execute("INSERT INTO channels (team_id, name, description, is_general) VALUES (%s,'General','Announcements and class discussion',1)", (tid,))
    return tid


def membership(team_id, user_id):
    """'owner', 'member' or None."""
    r = db.one('SELECT role FROM team_members WHERE team_id = %s AND user_id = %s', (team_id, user_id))
    return r['role'] if r else None


def team_member_ids(team_id):
    return [r['user_id'] for r in db.query('SELECT user_id FROM team_members WHERE team_id = %s', (team_id,))]


def team_student_ids(team_id):
    return [r['user_id'] for r in db.query("SELECT user_id FROM team_members WHERE team_id = %s AND role = 'member'", (team_id,))]


def general_channel(team_id):
    return db.one('SELECT * FROM channels WHERE team_id = %s ORDER BY is_general DESC, channel_id LIMIT 1', (team_id,))


def my_teams(user_id):
    return db.query("""SELECT t.*, m.role AS my_role,
                              (SELECT COUNT(*) FROM team_members x WHERE x.team_id = t.team_id AND x.role = 'member') AS students,
                              (SELECT session_id FROM sessions s WHERE s.team_id = t.team_id AND s.status = 'live'
                                ORDER BY session_id DESC LIMIT 1) AS live_session
                         FROM team_members m JOIN teams t ON t.team_id = m.team_id
                        WHERE m.user_id = %s ORDER BY t.name""", (user_id,))


def share_team(a, b):
    return bool(db.one("""SELECT 1 FROM team_members x JOIN team_members y ON y.team_id = x.team_id
                          WHERE x.user_id = %s AND y.user_id = %s LIMIT 1""", (a, b)))


# ---------------------------------------------------------------------
# Meetings (Session.startSession / endSession)
# ---------------------------------------------------------------------
def session_row(session_id):
    return db.one("""SELECT s.*, t.name AS team_name, t.code, t.owner_id, t.color, u.name AS owner_name
                       FROM sessions s JOIN teams t ON t.team_id = s.team_id JOIN users u ON u.user_id = t.owner_id
                      WHERE s.session_id = %s""", (session_id,))


def live_session(team_id):
    return db.one("SELECT * FROM sessions WHERE team_id = %s AND status = 'live' ORDER BY session_id DESC LIMIT 1", (team_id,))


def create_meeting(team_id, user_id, title, start_now, video_mode, scheduled_start=None, scheduled_end=None, channel_id=None):
    if start_now:
        existing = live_session(team_id)
        if existing:
            return existing['session_id'], False
    channel_id = channel_id or general_channel(team_id)['channel_id']
    sid = db.execute("""INSERT INTO sessions (team_id, channel_id, created_by, title, scheduled_start, scheduled_end,
                                              start_time, status, video_mode)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                     (team_id, channel_id, user_id, title[:200], scheduled_start, scheduled_end,
                      None, 'scheduled', video_mode))
    from . import teamsettings
    ts = teamsettings.get(team_id)              # the team's Control-center defaults for new meetings
    db.execute('UPDATE sessions SET monitoring_enabled = %s, allow_student_cam = %s, allow_student_mic = %s, audio_analysis = %s '
               'WHERE session_id = %s', (ts['monitoring_enabled'], ts['allow_student_cam'], ts['allow_student_mic'],
                                         ts['audio_analysis'], sid))
    if start_now:
        db.execute("UPDATE sessions SET status = 'live', start_time = NOW() WHERE session_id = %s", (sid,))
    db.execute("INSERT INTO posts (channel_id, author_id, kind, ref_id, body) VALUES (%s,%s,'meeting',%s,%s)",
               (channel_id, user_id, sid, title[:200]))
    return sid, True


def start_meeting(session_id):
    db.execute("UPDATE sessions SET status = 'live', start_time = COALESCE(start_time, NOW()) WHERE session_id = %s AND status = 'scheduled'",
               (session_id,))


def end_session(session_id):
    """Close the meeting and finalise attendance for every student in the team."""
    s = db.one('SELECT * FROM sessions WHERE session_id = %s', (session_id,))
    if not s or s['status'] == 'ended':
        return s
    if s['status'] == 'scheduled':
        db.execute("UPDATE sessions SET status = 'ended', start_time = NOW(), end_time = NOW() WHERE session_id = %s", (session_id,))
    else:
        db.execute("UPDATE sessions SET status = 'ended', end_time = NOW() WHERE session_id = %s", (session_id,))
    db.execute("""INSERT IGNORE INTO attendance (session_id, student_id, joined_at, present_seconds, attendance_percentage, status)
                  SELECT %s, m.user_id, NOW(), 0, 0, 'absent' FROM team_members m
                   WHERE m.team_id = %s AND m.role = 'member'""", (session_id, s['team_id']))
    db.execute('UPDATE attendance SET left_at = COALESCE(left_at, NOW()) WHERE session_id = %s', (session_id,))
    recompute_attendance(session_id)
    from . import camera
    camera.close_all(session_id)              # closes the camera history and stores approved-off / unavailable / disconnected time
    db.log('session_end', f"Meeting ended: {s['title']}", session_id=session_id)
    return db.one('SELECT * FROM sessions WHERE session_id = %s', (session_id,))


def session_seconds(session_id):
    r = db.one('SELECT TIMESTAMPDIFF(SECOND, start_time, COALESCE(end_time, NOW())) AS secs FROM sessions WHERE session_id = %s',
               (session_id,))
    return max(1, int(r['secs'] or 0)) if r and r['secs'] is not None else 1


def recompute_attendance(session_id, student_id=None):
    """Attendance.calculateAttendancePercentage(): time the face was seen ÷ meeting length."""
    cfg = current_app.config
    total = session_seconds(session_id)
    where, args = ('session_id = %s', [session_id]) if student_id is None else \
        ('session_id = %s AND student_id = %s', [session_id, student_id])
    db.execute(f"""UPDATE attendance
                     SET attendance_percentage = LEAST(100, ROUND(present_seconds * 100 / %s, 2)),
                         status = CASE WHEN present_seconds * 100 / %s >= %s THEN 'present'
                                       WHEN present_seconds * 100 / %s >= %s THEN 'partial'
                                       ELSE 'absent' END
                   WHERE {where}""",
               [total, total, cfg['ATTENDANCE_PRESENT_PCT'], total, cfg['ATTENDANCE_PARTIAL_PCT'], *args])


def mark_joined(session_id, student_id):
    db.execute("""INSERT INTO attendance (session_id, student_id, joined_at) VALUES (%s, %s, NOW())
                  ON DUPLICATE KEY UPDATE left_at = NULL""", (session_id, student_id))


def mark_left(session_id, student_id):
    db.execute('UPDATE attendance SET left_at = NOW() WHERE session_id = %s AND student_id = %s', (session_id, student_id))
    recompute_attendance(session_id, student_id)


# ---------------------------------------------------------------------
# Engagement + alerts
# ---------------------------------------------------------------------
def record_window(session_id, student_id, r):
    """Persist one analysis window; returns the stored alert rows."""
    db.execute("""INSERT INTO engagement_records
                    (session_id, student_id, status, attention_score, eye_aspect_ratio, mouth_aspect_ratio,
                     head_yaw, head_pitch, gaze_offset, posture_score, faces_count, identity_similarity,
                     identity_confidence, detected_objects, movement, confidence, source)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'device')""",
               (session_id, student_id, r.status, r.attention, r.ear, r.mar, r.yaw, r.pitch, r.gaze, r.drift,
                min(r.faces, 255), r.similarity, r.distance, json.dumps(r.objects) if r.objects else None,
                r.movement, r.confidence))
    from . import teamsettings
    for o in r.objects:
        if o['name'] in ('cell phone', 'book', 'laptop'):
            teamsettings.event(session_id, student_id, 'object', o['name'], o['confidence'])
    if r.high_movement:
        teamsettings.event(session_id, student_id, 'movement', f'{r.movement}% of frame per frame')
    present = r.raw_status != 'absent'
    db.execute(f"""UPDATE attendance SET present_seconds = present_seconds + %s
                   {', face_verified = 1' if r.verified else ''}
                   WHERE session_id = %s AND student_id = %s""",
               (int(round(r.seconds)) if present else 0, session_id, student_id))
    recompute_attendance(session_id, student_id)
    stored = []
    for a in r.alerts:
        aid = db.execute("""INSERT INTO alerts (session_id, student_id, type, severity, message, detected_objects)
                            VALUES (%s,%s,%s,%s,%s,%s)""",
                         (session_id, student_id, a['type'], a['severity'], a['message'][:255],
                          json.dumps(a['detected_objects']) if a['detected_objects'] else None))
        stored.append(alert_row(aid))
    return stored


def add_alert(session_id, student_id, kind, severity, message):
    aid = db.execute('INSERT INTO alerts (session_id, student_id, type, severity, message) VALUES (%s,%s,%s,%s,%s)',
                     (session_id, student_id, kind, severity, message[:255]))
    return alert_row(aid)


def alert_row(alert_id):
    a = db.one("""SELECT a.*, u.name AS student_name, s.roll_no FROM alerts a
                  JOIN users u ON u.user_id = a.student_id JOIN students s ON s.student_id = a.student_id
                  WHERE a.alert_id = %s""", (alert_id,))
    return shape_alert(a) if a else None


def shape_alert(a):
    return {
        'id': a['alert_id'], 'sessionId': a['session_id'], 'studentId': a['student_id'],
        'studentName': a.get('student_name'), 'rollNo': a.get('roll_no'),
        'type': a['type'], 'severity': a['severity'], 'message': a['message'],
        'detectedObjects': json.loads(a['detected_objects']) if a.get('detected_objects') else [],
        'acknowledged': bool(a['acknowledged']), 'createdAt': a['created_at'].isoformat() if a.get('created_at') else None,
    }


def dashboard(session_id, online_ids=()):
    """Instructor monitoring data (class diagram: Dashboard.refreshData / getStudentStatus)."""
    s = session_row(session_id)
    rows = db.query("""
        SELECT u.user_id, u.name, u.avatar_color, st.roll_no, st.face_registered,
               a.attendance_percentage, a.status AS attendance_status, a.face_verified,
               CASE WHEN a.present_seconds = 0 AND a.left_at = a.joined_at THEN NULL ELSE a.joined_at END AS joined_at, a.present_seconds,
               er.status, er.attention_score, er.eye_aspect_ratio, er.head_yaw, er.gaze_offset, er.identity_similarity
          FROM team_members m
          JOIN users u ON u.user_id = m.user_id
          JOIN students st ON st.student_id = m.user_id
          LEFT JOIN attendance a ON a.session_id = %s AND a.student_id = m.user_id
          LEFT JOIN engagement_records er ON er.record_id =
               (SELECT MAX(x.record_id) FROM engagement_records x WHERE x.session_id = %s AND x.student_id = m.user_id)
         WHERE m.team_id = %s AND m.role = 'member'
         ORDER BY u.name""", (session_id, session_id, s['team_id']))
    online = {int(i) for i in online_ids}
    from . import camera
    snap = camera.snapshot(session_id) if s['status'] == 'live' else {}
    spent = camera.durations(session_id)
    elapsed = session_seconds(session_id) if s['start_time'] else 0
    students = []
    for r in rows:
        on = r['user_id'] in online
        cam = snap.get(r['user_id'])
        d = spent.get(r['user_id'], {})
        if cam:
            cam_status, cam_label = cam['status'], cam['label']
        elif on:
            cam_status, cam_label = 'network_disconnected', camera.LABELS['network_disconnected']   # reconnecting
        else:
            cam_status = 'network_disconnected' if r['joined_at'] is not None else 'not_joined'
            cam_label = 'Disconnected' if r['joined_at'] is not None else 'Not joined'
        watching = bool(cam) and cam_status == 'active'
        state = (r['status'] or 'absent') if on else 'absent'
        engagement = ('focused' if state == 'present' else state) if watching else 'unknown'
        pct_live = round(100.0 * int(r['present_seconds'] or 0) / elapsed, 1) if elapsed else 0.0
        students.append({
            'camera': cam_status, 'cameraLabel': cam_label, 'engagement': engagement,
            'grant': bool(cam and cam['grant']), 'request': cam['request'] if cam else None,
            'approvedOffSeconds': d.get('approvedOff', 0), 'unavailableSeconds': d.get('unavailable', 0),
            'disconnectedSeconds': d.get('disconnected', 0), 'attendanceLivePct': min(100.0, pct_live),
            'id': r['user_id'], 'name': r['name'], 'color': r['avatar_color'], 'rollNo': r['roll_no'],
            'faceRegistered': bool(r['face_registered']), 'online': on, 'joined': r['joined_at'] is not None,
            'status': (r['status'] or 'absent') if on else 'absent',
            'attention': float(r['attention_score'] or 0) if on else 0.0,
            'attendancePct': float(r['attendance_percentage'] or 0), 'attendanceStatus': r['attendance_status'] or 'absent',
            'faceVerified': bool(r['face_verified']),
            'joinedAt': r['joined_at'].isoformat() if r['joined_at'] else None,
            'presentSeconds': int(r['present_seconds'] or 0),
        })
    counts = {k: sum(1 for r in students if r['status'] == k) for k in ('present', 'distracted', 'sleeping', 'absent')}
    seen = [r for r in students if r['engagement'] in ('focused', 'distracted', 'sleeping')]
    live = {
        'enrolled': len(students),
        'present': len(seen),                                          # in class, camera active, face seen
        'absent': sum(1 for r in students if not r['online'] or r['engagement'] == 'absent'),
        'cameraUnavailable': sum(1 for r in students if r['online'] and r['camera'] in camera.UNAVAILABLE + ('network_disconnected',)),
        'approvedOff': sum(1 for r in students if r['online'] and r['camera'] in camera.APPROVED_OFF),
        'sleeping': sum(1 for r in students if r['engagement'] == 'sleeping'),
        'distracted': sum(1 for r in students if r['engagement'] == 'distracted'),
        'pendingRequests': sum(1 for r in students if r['request']),
        'averageAttendance': round(sum(r['attendanceLivePct'] for r in students) / len(students), 1) if students else 0.0,
        'threshold': 75,
    }
    watched = [r['attention'] for r in students if r['online']]
    alerts = db.query("""SELECT a.*, u.name AS student_name, st.roll_no FROM alerts a
                           JOIN users u ON u.user_id = a.student_id JOIN students st ON st.student_id = a.student_id
                          WHERE a.session_id = %s ORDER BY a.alert_id DESC LIMIT 60""", (session_id,))
    return {
        'session': {'id': s['session_id'], 'title': s['title'], 'status': s['status'], 'team': s['team_name'], 'code': s['code'],
                    'seconds': session_seconds(session_id) if s['start_time'] else 0},
        'live': live,
        'summary': {'total': len(students), 'online': len(watched), **counts,
                    'averageAttention': round(sum(watched) / len(watched), 1) if watched else 0.0},
        'students': students,
        'alerts': [shape_alert(a) for a in alerts],
    }
