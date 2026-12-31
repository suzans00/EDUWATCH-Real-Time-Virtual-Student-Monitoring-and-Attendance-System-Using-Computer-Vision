"""
Teacher-controlled camera permissions and camera availability (v7).

A website cannot physically stop someone from switching their camera off (browser settings, the OS, a laptop
switch). So EDUWatch does not pretend to. Instead it:

  • removes the in-app way to switch the camera off during a monitored class: the student asks the teacher
    ("Request camera off", with a reason) and the camera goes off only after the teacher approves;
  • detects every other way the camera can stop (track ended or paused, permission revoked, no device,
    no heartbeat, network lost) and reports it to the teacher as "camera unavailable";
  • never scores an unavailable camera as absent, sleeping or distracted, and keeps that time apart from
    verified presence in the attendance record.

Everything is decided on the server: a student's socket cannot approve, revoke or skip a request.

Camera status values (stored in camera_status_logs.camera_status):
  active              camera on and live
  off_granted         camera off with the teacher's permission
  off_teacher         camera turned off by the teacher
  requested           camera off and the student has asked for it to be allowed back on
  disconnected        track ended or paused, no device, or no heartbeat
  denied              the browser's camera permission is blocked
  reconnect_required  camera off without permission (or the teacher asked for it back): must be turned on
  network_disconnected  the student's connection to the class dropped (logged only; the student is not in the room)
"""
import logging
import threading
import time

from flask import request

from . import db, services, socketio

log = logging.getLogger(__name__)

LABELS = {
    'active': 'Camera active',
    'off_granted': 'Camera off – permission granted',
    'off_teacher': 'Camera off – turned off by teacher',
    'requested': 'Camera access requested',
    'disconnected': 'Camera disconnected',
    'denied': 'Camera permission denied',
    'reconnect_required': 'Camera reconnection required',
    'network_disconnected': 'Disconnected',
}
APPROVED_OFF = ('off_granted', 'off_teacher')
UNAVAILABLE = ('disconnected', 'denied', 'requested', 'reconnect_required')
HEARTBEAT_SECONDS = 5        # the student's page reports its camera this often
STALE_SECONDS = 15           # no report for this long = camera disconnected
ALERT_AFTER_SECONDS = 5      # a short blip (a mute for 2 s) does not alert the teacher
ALERT_REPEAT_SECONDS = 60

_open_logs = {}              # (session_id, student_id) → (log_id, status)
_alerted = {}                # (session_id, student_id) → (status, time alerted)
_checker = None


def _rt():
    from . import realtime
    return realtime


# ----------------------------------------------------------------------------------------------- status
def status_of(p, now=None, all_off=False, rules=True):
    """The camera status of one student participant (a dict from realtime._participants).
    all_off: the teacher switched every student camera off; rules: the class is monitored (camera rules apply)."""
    now = now or time.time()
    if p.get('camDenied'):
        return 'denied'
    if p.get('cam'):
        if p.get('camTrack') in ('ended', 'none', 'muted'):
            return 'disconnected'
        if p.get('camSeen') and now - p['camSeen'] > STALE_SECONDS:
            return 'disconnected'
        return 'reconnect_required' if p.get('camRequired') and p.get('camTrack') != 'live' else 'active'
    if p.get('camLocked') or all_off:
        return 'requested' if (p.get('camRequest') or {}).get('type') == 'camera_on' else 'off_teacher'
    if p.get('camGrant') or not rules:
        return 'off_granted'
    if (p.get('camRequest') or {}).get('type') == 'camera_on':
        return 'requested'
    if p.get('camTrack') in ('ended', 'none'):
        return 'disconnected'
    return 'reconnect_required'


def _ctx(session_id):
    from . import classroom
    return {'all_off': classroom.settings_for(session_id).get('allowCam') is False, 'rules': enforced(session_id)}


def enforced(session_id):
    """Camera rules apply while the class is monitored (the teacher can pause monitoring)."""
    return _rt().monitoring_active(session_id)


def snapshot(session_id):
    """For the teacher's dashboard: {student user_id: {...}} for students in the meeting right now."""
    rt = _rt()
    now = time.time()
    ctx = _ctx(session_id)
    out = {}
    with rt._lock:
        for p in rt._participants.get(session_id, {}).values():
            if p['role'] != 'student':
                continue
            st = status_of(p, now, **ctx)
            req = p.get('camRequest')
            out[p['userId']] = {
                'status': st, 'label': LABELS[st], 'grant': bool(p.get('camGrant')), 'locked': bool(p.get('camLocked')),
                'request': ({'id': req['id'], 'type': req['type'], 'reason': req.get('reason') or '', 'at': req['at']}
                            if req else None),
            }
    return out


def durations(session_id):
    """Seconds per camera status so far, per student, from the status history (open rows counted up to now)."""
    rows = db.query("""SELECT student_id, camera_status,
                              SUM(TIMESTAMPDIFF(SECOND, started_at, COALESCE(ended_at, NOW()))) AS secs
                         FROM camera_status_logs WHERE session_id = %s
                        GROUP BY student_id, camera_status""", (session_id,))
    out = {}
    for r in rows:
        d = out.setdefault(r['student_id'], {'approvedOff': 0, 'unavailable': 0, 'disconnected': 0, 'active': 0})
        secs = int(r['secs'] or 0)
        if r['camera_status'] in APPROVED_OFF:
            d['approvedOff'] += secs
        elif r['camera_status'] in UNAVAILABLE:
            d['unavailable'] += secs
        elif r['camera_status'] == 'network_disconnected':
            d['disconnected'] += secs
        else:
            d['active'] += secs
    return out


# ----------------------------------------------------------------------------------------------- history
def _team_of(session_id):
    s = services.session_row(session_id)
    return s['team_id'] if s else None


def log_status(session_id, student_id, status):
    """Close the open history row of this student (if its status changed) and open a new one."""
    key = (session_id, student_id)
    cur = _open_logs.get(key)
    if cur and cur[1] == status:
        return
    if cur:
        db.execute("""UPDATE camera_status_logs SET ended_at = NOW(),
                             duration_seconds = TIMESTAMPDIFF(SECOND, started_at, NOW()) WHERE log_id = %s""", (cur[0],))
    if status is None:
        _open_logs.pop(key, None)
        return
    team_id = _team_of(session_id)
    if not team_id:
        return
    lid = db.execute("""INSERT INTO camera_status_logs (session_id, team_id, student_id, camera_status)
                        VALUES (%s,%s,%s,%s)""", (session_id, team_id, student_id, status))
    _open_logs[key] = (lid, status)


def close_all(session_id):
    """The class ended: close every open history row and store the totals in the attendance rows."""
    for key in [k for k in _open_logs if k[0] == session_id]:
        log_status(key[0], key[1], None)
    db.execute("""UPDATE camera_status_logs SET ended_at = NOW(), duration_seconds = TIMESTAMPDIFF(SECOND, started_at, NOW())
                   WHERE session_id = %s AND ended_at IS NULL""", (session_id,))
    for sid_key in [k for k in _alerted if k[0] == session_id]:
        _alerted.pop(sid_key, None)
    store_totals(session_id)


def store_totals(session_id):
    for student_id, d in durations(session_id).items():
        db.execute("""UPDATE attendance SET approved_off_seconds = %s, unavailable_seconds = %s, disconnected_seconds = %s
                       WHERE session_id = %s AND student_id = %s""",
                   (d['approvedOff'], d['unavailable'], d['disconnected'], session_id, student_id))


# ----------------------------------------------------------------------------------------------- updates
def refresh(session_id, p, notify=True):
    """Recompute one student's camera status; log it, tell the teacher, and alert when it stays unavailable."""
    if p.get('role') != 'student':
        return
    st = status_of(p, **_ctx(session_id))
    prev = p.get('camStatus')
    p['camStatus'] = st
    if st == prev:
        return
    p['camStatusSince'] = time.time()
    try:
        log_status(session_id, p['userId'], st)
    except Exception:  # noqa: BLE001 — history must never break the class
        log.exception('camera history not saved')
    if notify:
        req = p.get('camRequest')
        socketio.emit('camera_update', {
            'userId': p['userId'], 'name': p['name'], 'status': st, 'label': LABELS[st], 'previous': prev,
            'grant': bool(p.get('camGrant')), 'locked': bool(p.get('camLocked')),
            'request': ({'id': req['id'], 'type': req['type'], 'reason': req.get('reason') or '', 'at': req['at']} if req else None),
            'at': time.strftime('%Y-%m-%dT%H:%M:%S')}, to=f'monitor:{session_id}')
        socketio.emit('camera_self', {'status': st, 'label': LABELS[st], 'grant': bool(p.get('camGrant')),
                                      'locked': bool(p.get('camLocked')),
                                      'pending': (req or {}).get('type')}, to=p['sid'])


def _alert(session_id, p, st):
    key = (session_id, p['userId'])
    last = _alerted.get(key)
    if last and last[0] == st and time.time() - last[1] < ALERT_REPEAT_SECONDS:
        return
    _alerted[key] = (st, time.time())
    msg = {'disconnected': 'Camera disconnected – monitoring unavailable',
           'denied': 'Camera permission blocked in the browser – monitoring unavailable',
           'reconnect_required': 'Camera turned off without permission – monitoring unavailable'}.get(st, LABELS[st])
    try:
        a = services.add_alert(session_id, p['userId'], 'camera_unavailable', 'medium', msg)
        socketio.emit('alert', a, to=f'monitor:{session_id}')
    except Exception:  # noqa: BLE001
        log.exception('camera alert not saved')


def purge_old(days):
    """Delete closed camera status rows older than `days` (privacy retention). Requests stay: they are the audit trail
    and the attendance totals are already stored on the attendance rows."""
    if not days or days <= 0:
        return 0
    return db.execute('DELETE FROM camera_status_logs WHERE ended_at IS NOT NULL AND ended_at < NOW() - INTERVAL %s DAY',
                      (int(days),)) or 0


def _check_loop(app):
    """Every few seconds: stale heartbeats become 'disconnected'; unavailable cameras alert the teacher once settled."""
    rt = _rt()
    last_purge = 0
    while True:
        time.sleep(HEARTBEAT_SECONDS)
        if time.time() - last_purge > 6 * 3600:
            last_purge = time.time()
            try:
                with app.app_context():
                    purge_old(app.config.get('CAMERA_LOG_RETENTION_DAYS', 365))
            except Exception:  # noqa: BLE001
                log.exception('camera log retention failed')
        try:
            with app.app_context():
                with rt._lock:
                    items = [(sid, p) for sid, room in rt._participants.items() for p in room.values() if p['role'] == 'student']
                for session_id, p in items:
                    if not enforced(session_id):
                        continue
                    refresh(session_id, p)
                    st = p.get('camStatus')
                    if st in ('disconnected', 'denied', 'reconnect_required') and \
                            time.time() - p.get('camStatusSince', 0) >= ALERT_AFTER_SECONDS:
                        _alert(session_id, p, st)
                    elif st == 'active':
                        _alerted.pop((session_id, p['userId']), None)
        except Exception:  # noqa: BLE001
            log.exception('camera check failed')


def init(app):
    global _checker
    if _checker is None and not app.config.get('TESTING_NO_CAMERA_THREAD'):
        _checker = threading.Thread(target=_check_loop, args=(app,), name='camera-check', daemon=True)
        _checker.start()


# ----------------------------------------------------------------------------------------------- hooks
def on_join(session_id, p):
    """A student joined: restore an approved permission or a pending request, and start the history."""
    if p['role'] != 'student':
        return
    p['camSeen'] = time.time()
    p['camTrack'] = 'live' if p.get('cam') else 'none'
    r = db.one("""SELECT request_id, request_type, reason, status, requested_at FROM camera_permission_requests
                   WHERE session_id = %s AND student_id = %s AND request_type IN ('camera_off','camera_on')
                   ORDER BY request_id DESC LIMIT 1""", (session_id, p['userId']))
    if r and r['status'] == 'approved' and r['request_type'] == 'camera_off':
        p['camGrant'] = True
    if r and r['status'] == 'pending':
        p['camRequest'] = {'id': r['request_id'], 'type': r['request_type'], 'reason': r['reason'],
                           'at': r['requested_at'].isoformat()}
    p['camStatus'] = None                 # refresh() logs the status now (and closes a 'network_disconnected' row)
    refresh(session_id, p, notify=False)


def self_state(session_id, p):
    """What the student's own page needs on joining."""
    st = status_of(p, **_ctx(session_id))
    return {'status': st, 'label': LABELS[st], 'grant': bool(p.get('camGrant')), 'locked': bool(p.get('camLocked')),
            'pending': (p.get('camRequest') or {}).get('type')}


def on_leave(session_id, p, dropped):
    """A student left the meeting. A dropped connection is logged as 'network_disconnected' until they return."""
    if p['role'] != 'student':
        return
    try:
        log_status(session_id, p['userId'], 'network_disconnected' if dropped else None)
    except Exception:  # noqa: BLE001
        log.exception('camera history not saved')


def on_media_state(session_id, p, cam_on):
    """The student's page switched its camera. Off is only accepted as 'allowed' with the teacher's permission.
    Returns the message to send back to the student when the switch was not allowed (or None)."""
    if p['role'] != 'student':
        return None
    if cam_on:
        p['camTrack'] = 'live'
        p['camSeen'] = time.time()
        p['camRequired'] = False
        if p.get('camGrant'):
            p['camGrant'] = False            # permission used: turning the camera back on ends it
            db.execute("""UPDATE camera_permission_requests SET status = 'cancelled', reviewed_at = COALESCE(reviewed_at, NOW())
                           WHERE session_id = %s AND student_id = %s AND request_type = 'camera_off' AND status = 'approved'""",
                       (session_id, p['userId']))
        return None
    from . import classroom
    if not enforced(session_id) or p.get('camGrant') or p.get('camLocked') or classroom.settings_for(session_id).get('allowCam') is False:
        return None
    # switched off without permission (a modified page, or an old one): it cannot be stopped, but it is not allowed
    return {'reason': 'permission', 'message': 'Your teacher must approve turning the camera off. Please turn it back on.'}


# ----------------------------------------------------------------------------------------------- socket events
def _student():
    rt = _rt()
    c, p = rt._me_in_meeting()
    if not p or p['role'] != 'student':
        return None, None, None
    return c, p, c['meeting']


def _teacher():
    rt = _rt()
    c, p = rt._me_in_meeting()
    if not p or not c.get('owner'):
        return None, None
    return c, c['meeting']


def _find_student(session_id, user_id):
    rt = _rt()
    with rt._lock:
        return [p for p in rt._participants.get(session_id, {}).values() if p['userId'] == user_id and p['role'] == 'student']


@socketio.on('cam_report')
def on_cam_report(data):
    """The student's page reports its camera: on every track event and as a heartbeat every few seconds."""
    c, p, session_id = _student()
    if not p or not isinstance(data, dict):
        return
    track = data.get('track')
    if track not in ('live', 'ended', 'muted', 'none'):
        return
    p['camTrack'] = track
    p['camDenied'] = bool(data.get('denied'))
    p['camSeen'] = time.time()
    refresh(session_id, p)


@socketio.on('cam_request')
def on_cam_request(data):
    """Student: ask to switch the camera off (reason required) or to be allowed to switch it back on."""
    c, p, session_id = _student()
    if not p or not isinstance(data, dict):
        return {'ok': False, 'error': 'Join the class first.'}
    kind = data.get('type')
    reason = str(data.get('reason') or '').strip()[:300]
    if kind not in ('camera_off', 'camera_on'):
        return {'ok': False, 'error': 'Unknown request.'}
    if kind == 'camera_off' and len(reason) < 3:
        return {'ok': False, 'error': 'Please write a short reason for your teacher.'}
    if kind == 'camera_off' and (p.get('camGrant') or not p.get('cam')):
        return {'ok': False, 'error': 'Your camera is already off.'}
    if kind == 'camera_on' and not p.get('camLocked'):
        return {'ok': False, 'error': 'You can turn your camera on yourself.'}
    if p.get('camRequest'):
        return {'ok': False, 'error': 'Your teacher has not answered your last request yet.'}
    team_id = _team_of(session_id)
    rid = db.execute("""INSERT INTO camera_permission_requests (session_id, team_id, student_id, request_type, reason)
                        VALUES (%s,%s,%s,%s,%s)""", (session_id, team_id, p['userId'], kind, reason or None))
    p['camRequest'] = {'id': rid, 'type': kind, 'reason': reason, 'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    what = 'to turn the camera off' if kind == 'camera_off' else 'to turn the camera back on'
    try:
        a = services.add_alert(session_id, p['userId'], 'camera_request', 'low',
                               f'Asks {what}' + (f': “{reason}”' if reason else ''))
        socketio.emit('alert', a, to=f'monitor:{session_id}')
    except Exception:  # noqa: BLE001
        log.exception('camera request alert not saved')
    socketio.emit('camera_request', {'id': rid, 'userId': p['userId'], 'name': p['name'], 'type': kind, 'reason': reason,
                                     'at': p['camRequest']['at']}, to=f'monitor:{session_id}')
    refresh(session_id, p)
    return {'ok': True, 'id': rid}


@socketio.on('cam_decide')
def on_cam_decide(data):
    """Teacher: approve or reject a student's request (only the class owner, checked here)."""
    c, session_id = _teacher()
    if not c or not isinstance(data, dict):
        return {'ok': False, 'error': 'Only the class teacher can do that.'}
    try:
        rid = int(data.get('requestId'))
    except (TypeError, ValueError):
        return {'ok': False, 'error': 'Unknown request.'}
    approve = bool(data.get('approve'))
    r = db.one("""SELECT * FROM camera_permission_requests WHERE request_id = %s AND session_id = %s""", (rid, session_id))
    if not r or r['status'] != 'pending':
        return {'ok': False, 'error': 'That request was already answered.'}
    db.execute("""UPDATE camera_permission_requests SET status = %s, teacher_id = %s, reviewed_at = NOW()
                   WHERE request_id = %s AND status = 'pending'""", ('approved' if approve else 'rejected', c['user_id'], rid))
    rt = _rt()
    targets = _find_student(session_id, r['student_id'])
    with rt._lock:
        for p in targets:
            p['camRequest'] = None
            if approve and r['request_type'] == 'camera_off':
                p['camGrant'] = True
            if approve and r['request_type'] == 'camera_on':
                p['camLocked'] = False
                rt._media_locks.setdefault(session_id, {}).setdefault(r['student_id'], {})['cam'] = False
    for p in targets:
        socketio.emit('camera_decision', {'type': r['request_type'], 'approved': approve,
                                          'at': time.strftime('%Y-%m-%dT%H:%M:%S')}, to=p['sid'])
        if approve and r['request_type'] == 'camera_on':     # unlocked: the student taps "Turn on" (never switched on for them)
            socketio.emit('media_control', {'kind': 'cam', 'on': True, 'by': c['name']}, to=p['sid'])
        socketio.emit('participant_updated', rt._public(p), to=f'meet:{session_id}')
        refresh(session_id, p)
    from . import teamsettings
    teamsettings.event(session_id, r['student_id'], 'camera_permission',
                       f"{r['request_type'].replace('_', ' ')} {'approved' if approve else 'rejected'} by teacher")
    return {'ok': True}


@socketio.on('cam_revoke')
def on_cam_revoke(data):
    """Teacher: take back a camera-off permission, or ask a student to turn the camera on (send a camera request)."""
    c, session_id = _teacher()
    if not c or not isinstance(data, dict):
        return {'ok': False, 'error': 'Only the class teacher can do that.'}
    try:
        uid = int(data.get('userId'))
    except (TypeError, ValueError):
        return {'ok': False, 'error': 'Unknown student.'}
    targets = _find_student(session_id, uid)
    if not targets:
        return {'ok': False, 'error': 'That student is not in the meeting.'}
    team_id = _team_of(session_id)
    revoked = False
    rt = _rt()
    with rt._lock:
        for p in targets:
            revoked = revoked or bool(p.get('camGrant'))
            p['camGrant'] = False
            p['camRequired'] = True
            if p.get('camLocked'):                      # turned off by the teacher: asking for it back unlocks it
                p['camLocked'] = False
                rt._media_locks.setdefault(session_id, {}).setdefault(uid, {})['cam'] = False
    if revoked:
        db.execute("""UPDATE camera_permission_requests SET status = 'revoked', teacher_id = %s, reviewed_at = NOW()
                       WHERE session_id = %s AND student_id = %s AND request_type = 'camera_off' AND status = 'approved'""",
                   (c['user_id'], session_id, uid))
    db.execute("""INSERT INTO camera_permission_requests (session_id, team_id, student_id, teacher_id, request_type, status, reviewed_at)
                  VALUES (%s,%s,%s,%s,'teacher_request','sent',NOW())""", (session_id, team_id, uid, c['user_id']))
    for p in targets:
        socketio.emit('camera_required', {'revoked': revoked, 'at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                                          'message': 'Your teacher needs your camera on.'}, to=p['sid'])
        socketio.emit('participant_updated', rt._public(p), to=f'meet:{session_id}')
        refresh(session_id, p)
    return {'ok': True, 'revoked': revoked}


def history(session_id):
    """Every camera request and decision of a class, newest first (audit trail for the report)."""
    return db.query("""SELECT r.*, u.name AS student_name, st.roll_no, t.name AS teacher_name
                         FROM camera_permission_requests r
                         JOIN users u ON u.user_id = r.student_id
                         JOIN students st ON st.student_id = r.student_id
                    LEFT JOIN users t ON t.user_id = r.teacher_id
                        WHERE r.session_id = %s ORDER BY r.request_id DESC""", (session_id,))
