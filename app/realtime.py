"""
Real-time layer (Flask-SocketIO) — report §6.1.4 / §6.1.6.

Rooms
  user:<id>        every tab of a signed-in user (notifications, private chat, presence)
  team:<id>        people looking at a team page (new posts appear live)
  meet:<sid>       everyone in a meeting (chat, hands, reactions, participants)
  monitor:<sid>    the instructor(s) of a meeting (student status + alerts)

Meetings
  • Video/audio: LiveKit Cloud (SFU, everyone sees everyone) when configured; otherwise
    peer-to-peer WebRTC in a star (each student ↔ instructor), signalled through here.
  • Monitoring: each student's browser sends a small JPEG ~2×/s ('frame'). Frames are analysed
    on a worker pool (one in flight per student). Every 3-s window produces a status for the
    instructor and a private notice for the student; alerts are stored in MySQL.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from flask import request, session
from flask_socketio import emit, join_room, leave_room

from . import db, services, socketio, vision
from .vision.engine import StudentMonitor

log = logging.getLogger(__name__)

_lock = threading.RLock()
_clients = {}          # socket sid → {'user_id','role','name','color','meeting': session_id|None}
_participants = {}     # session_id → {socket sid: participant dict}
_monitors = {}         # socket sid → StudentMonitor
_media_locks = {}      # session_id → {student user_id: {'mic': bool, 'cam': bool}} — turned off by the teacher
_busy = set()
_online = {}           # user_id → number of open sockets
_reconnecting = {}     # (session_id, user_id) → time the connection dropped; not counted as "left" during the grace time
_app = None
_pool = None

REACTIONS = {'👍', '❤️', '👏', '😂', '😮', '🎉'}


def init(app):
    global _app, _pool
    _app = app
    _pool = ThreadPoolExecutor(max_workers=max(1, app.config.get('ANALYSIS_WORKERS', 4)), thread_name_prefix='vision')
    vision.init(app)
    from . import audio, camera, classroom, roomcam  # noqa: F401 — registers relay, screen, whiteboard, poll, room, audio, camera handlers
    camera.init(app)


def _app_ref():
    return {'app': _app}


# ----------------------------------------------------------------------
# Helpers for HTTP routes
# ----------------------------------------------------------------------
def online_students(session_id):
    with _lock:
        return [p['userId'] for p in _participants.get(session_id, {}).values() if p['role'] == 'student']


def students_in_class(session_id):
    """Students in the class, counting those whose connection dropped a moment ago and may come back."""
    with _lock:
        back = [u for (s, u) in _reconnecting if s == session_id]
    return online_students(session_id) + back


def participant_count(session_id):
    with _lock:
        return len({p['userId'] for p in _participants.get(session_id, {}).values()})


def is_online(user_id):
    return _online.get(int(user_id), 0) > 0


def close_session(session_id):
    socketio.emit('meeting_ended', {'sessionId': session_id}, to=f'meet:{session_id}')
    with _lock:
        for sid in list(_participants.get(session_id, {})):
            c = _clients.get(sid)
            if c:
                c['meeting'] = None
            m = _monitors.pop(sid, None)
            if m:
                _pool.submit(m.close)
        gone = list(_participants.pop(session_id, {}) or {})
        _media_locks.pop(session_id, None)
        for key in [k for k in _reconnecting if k[0] == session_id]:
            _reconnecting.pop(key, None)        # the class is over: nobody is "reconnecting" to it any more
        _sched_cache.pop(session_id, None)
    for sid in gone:
        try:
            leave_room(f'meet:{session_id}', sid=sid, namespace='/')
            leave_room(f'monitor:{session_id}', sid=sid, namespace='/')
        except Exception:  # noqa: BLE001 — socket may already be gone
            pass
    from . import audio, classroom, roomcam
    with classroom._lock:
        for sid in gone:
            classroom._nudge.pop(sid, None)
    classroom.on_close(session_id)
    roomcam.on_close(session_id)
    audio.on_close(session_id)


def emit_post(team_id, payload):
    socketio.emit('post', payload, to=f'team:{team_id}')


# ----------------------------------------------------------------------
# Connection + presence
# ----------------------------------------------------------------------
@socketio.on('connect')
def on_connect(auth=None):
    if session.get('role') not in ('instructor', 'student'):
        return False
    uid = session['user_id']
    with _lock:
        _clients[request.sid] = {'user_id': uid, 'role': session['role'], 'name': session.get('name', ''),
                                 'color': session.get('color', '#1d5fbf'), 'meeting': None}
        _online[uid] = _online.get(uid, 0) + 1
        first = _online[uid] == 1
    join_room(f'user:{uid}')
    if first:
        socketio.emit('presence', {'userId': uid, 'online': True})
    return True


@socketio.on('disconnect')
def on_disconnect(*_args):
    _leave_meeting(request.sid, dropped=True)
    with _lock:
        c = _clients.pop(request.sid, None)
        last = False
        if c:
            _online[c['user_id']] = max(0, _online.get(c['user_id'], 1) - 1)
            last = _online[c['user_id']] == 0
    if c and last:
        try:
            db.execute('UPDATE users SET last_seen = NOW() WHERE user_id = %s', (c['user_id'],))
        except Exception:  # noqa: BLE001
            pass
        socketio.emit('presence', {'userId': c['user_id'], 'online': False})


@socketio.on('who_is_online')
def on_who(data):
    ids = (data or {}).get('ids') or []
    return {str(int(i)): is_online(i) for i in ids[:500] if str(i).isdigit()}


@socketio.on('watch_team')
def on_watch_team(data):
    c = _clients.get(request.sid)
    try:
        team_id = int((data or {}).get('teamId'))
    except (TypeError, ValueError):
        return {'ok': False}
    if not c or not services.membership(team_id, c['user_id']):
        return {'ok': False}
    join_room(f'team:{team_id}')
    return {'ok': True}


# ----------------------------------------------------------------------
# Meetings
# ----------------------------------------------------------------------
def _public(p):
    out = {k: p[k] for k in ('sid', 'userId', 'name', 'role', 'color', 'hand', 'mic', 'cam', 'screen')}
    out['micLocked'], out['camLocked'] = bool(p.get('micLocked')), bool(p.get('camLocked'))
    return out


@socketio.on('join_meeting')
def on_join_meeting(data):
    c = _clients.get(request.sid)
    try:
        session_id = int((data or {}).get('sessionId'))
    except (TypeError, ValueError):
        return {'ok': False, 'error': 'Bad meeting.'}
    s = services.session_row(session_id)
    if not c or not s:
        return {'ok': False, 'error': 'Meeting not found.'}
    role = services.membership(s['team_id'], c['user_id'])
    if not role:
        return {'ok': False, 'error': 'You are not a member of this classroom.'}
    if s['status'] != 'live':
        return {'ok': False, 'error': 'This meeting is not live.', 'status': s['status']}
    if c['meeting'] and c['meeting'] != session_id:
        _leave_meeting(request.sid)
    if (data or {}).get('room'):
        if c['role'] != 'instructor' or role != 'owner':
            return {'ok': False, 'error': 'Only the class instructor can use a device as the classroom camera.'}
        from . import roomcam
        return roomcam.join(request.sid, c, session_id, s)

    teacher = c['role'] == 'instructor' and role == 'owner'      # the teacher of THIS class (not just any instructor)
    p = {'sid': request.sid, 'userId': c['user_id'], 'name': c['name'], 'role': c['role'], 'color': c['color'],
         'hand': False, 'mic': bool((data or {}).get('mic')), 'cam': bool((data or {}).get('cam', True)), 'screen': False,
         'isOwner': teacher}
    replaced = []
    with _lock:
        lock = _media_locks.get(session_id, {}).get(c['user_id'], {}) if c['role'] == 'student' else {}
        p['micLocked'], p['camLocked'] = bool(lock.get('mic')), bool(lock.get('cam'))
        if p['micLocked']:
            p['mic'] = False
        if p['camLocked']:
            p['cam'] = False
        room = _participants.setdefault(session_id, {})
        if c['role'] == 'student':
            # one connection per student: an older tab is replaced
            for osid, op in list(room.items()):
                if op['userId'] == c['user_id'] and osid != request.sid:
                    replaced.append(osid)
        c['meeting'] = session_id
        c['owner'] = teacher
        room[request.sid] = p
        _reconnecting.pop((session_id, c['user_id']), None)
    for osid in replaced:
        socketio.emit('replaced', {}, to=osid)
        _leave_meeting(osid, quiet=True)

    join_room(f'meet:{session_id}')
    if teacher:
        join_room(f'monitor:{session_id}')          # monitoring data goes to the class teacher only
    else:
        st = db.one('SELECT face_registered, ear_baseline, yaw_baseline, pitch_baseline, gaze_baseline FROM students WHERE student_id = %s',
                    (c['user_id'],))
        baseline = None
        if st and st['ear_baseline'] is not None:
            baseline = {'ear': float(st['ear_baseline']), 'yaw': float(st['yaw_baseline'] or 0),
                        'pitch': float(st['pitch_baseline'] or 0), 'gaze': float(st['gaze_baseline'] or 0)}
        from . import teamsettings
        with _lock:
            _monitors[request.sid] = StudentMonitor(c['user_id'], vision.engine_config(_app.config, teamsettings.get(s['team_id'])),
                                                    faces=vision.faces(),
                                                    detector=vision.detector(), face_registered=bool(st and st['face_registered']),
                                                    baseline=baseline)
        services.mark_joined(session_id, c['user_id'])
        db.log('join', 'Joined meeting', user_id=c['user_id'], session_id=session_id)
        from . import camera
        with _lock:
            camera.on_join(session_id, p)
        p['faceRegistered'] = bool(st and st['face_registered'])
        p['calibrated'] = baseline is not None

    emit('participant_joined', _public(p), to=f'meet:{session_id}', include_self=False)
    with _lock:
        everyone = [_public(x) for x in _participants[session_id].values()]
    history = db.query("""SELECT m.message_id, m.body, m.file_id, m.created_at, u.user_id, u.name, u.avatar_color
                            FROM meeting_messages m JOIN users u ON u.user_id = m.user_id
                           WHERE m.session_id = %s ORDER BY m.message_id DESC LIMIT 100""", (session_id,))
    from . import classroom
    extra = classroom.join_state(session_id, request.sid)
    socketio.start_background_task(classroom.after_join, session_id, request.sid)
    return {'ok': True, 'me': _public(p), 'participants': everyone,
            'locks': {'mic': p['micLocked'], 'cam': p['camLocked']},
            'faceRegistered': p.get('faceRegistered'), 'calibrated': p.get('calibrated'),
            'camera': _camera_self(session_id, p),
            'fps': _app.config['ANALYSIS_FPS'],
            'chat': [_chat_out(r) for r in reversed(history)], **extra}


def _camera_self(session_id, p):
    if p['role'] != 'student':
        return None
    from . import camera
    return camera.self_state(session_id, p)


def _chat_out(r):
    from .teams import file_info
    return {'id': r['message_id'], 'body': r['body'], 'at': r['created_at'].isoformat(), 'userId': r['user_id'],
            'name': r['name'], 'color': r['avatar_color'], 'file': file_info(r.get('file_id'))}


@socketio.on('leave_meeting')
def on_leave_meeting(_data=None):
    _leave_meeting(request.sid)


def _leave_meeting(sid, quiet=False, dropped=False):
    with _lock:
        c = _clients.get(sid)
        if not c or not c['meeting']:
            return
        session_id = c['meeting']
        c['meeting'] = None
        p = _participants.get(session_id, {}).pop(sid, None)
        m = _monitors.pop(sid, None)
    from . import roomcam
    roomcam.leave(sid, session_id)
    if m:
        _pool.submit(m.close)
    try:
        leave_room(f'meet:{session_id}', sid=sid)
        leave_room(f'monitor:{session_id}', sid=sid)
    except Exception:  # noqa: BLE001 — socket may already be gone
        pass
    if not p:
        return
    from . import camera, classroom
    with _app.app_context():
        classroom.on_leave(session_id, sid)
        camera.on_leave(session_id, p, dropped and p['role'] == 'student')
    socketio.emit('participant_left', {'sid': sid, 'userId': p['userId'], 'name': p['name'], 'role': p['role'],
                                       'dropped': dropped, 'replaced': quiet}, to=f'meet:{session_id}')
    if p['role'] == 'student':
        with _app.app_context():
            still_here = p['userId'] in online_students(session_id)
        if still_here:
            return
        grace = float(_app.config.get('RECONNECT_GRACE_SECONDS', 30))
        if dropped and grace > 0:
            # The connection dropped (Wi-Fi blip, laptop asleep, page reload): wait before calling it "left",
            # so a student who comes straight back is not marked as leaving or absent.
            key, at = (session_id, p['userId']), time.time()
            with _lock:
                _reconnecting[key] = at
            socketio.start_background_task(_left_after_grace, key, at, grace, quiet)
        else:
            _mark_left(session_id, p['userId'], quiet)


def _left_after_grace(key, at, grace, quiet):
    time.sleep(grace)
    with _lock:
        if _reconnecting.get(key) != at:
            return                                   # came back (or dropped again later; that one decides)
        _reconnecting.pop(key, None)
    session_id, user_id = key
    if user_id not in online_students(session_id):
        _mark_left(session_id, user_id, quiet)


def _mark_left(session_id, user_id, quiet=False):
    try:
        with _app.app_context():
            s = db.one('SELECT status FROM sessions WHERE session_id = %s', (session_id,))
            if not s or s['status'] != 'live':
                return                               # ending the class already closed everyone's attendance
            services.mark_left(session_id, user_id)
            if not quiet:
                a = services.add_alert(session_id, user_id, 'left_class', 'low', 'Student left the meeting')
                socketio.emit('alert', a, to=f'monitor:{session_id}')
    except Exception:  # noqa: BLE001 — logged; never shown to users
        log.exception('could not record that student %s left session %s', user_id, session_id)


def _me_in_meeting():
    c = _clients.get(request.sid)
    if not c or not c['meeting']:
        return None, None
    with _lock:
        return c, _participants.get(c['meeting'], {}).get(request.sid)


@socketio.on('meeting_chat')
def on_meeting_chat(data):
    c, p = _me_in_meeting()
    body = ((data or {}).get('body') or '').strip()[:2000]
    fid = (data or {}).get('fileId')
    if fid:
        # only a file this person uploaded to this meeting's team
        ok = db.one("""SELECT 1 FROM files f JOIN sessions s ON s.team_id = f.team_id
                       WHERE f.file_id = %s AND f.uploader_id = %s AND s.session_id = %s""", (fid, c['user_id'] if c else 0, c['meeting'] if c else 0))
        fid = int(fid) if ok else None
    if not p or (not body and not fid):
        return {'ok': False}
    mid = db.execute('INSERT INTO meeting_messages (session_id, user_id, body, file_id) VALUES (%s,%s,%s,%s)',
                     (c['meeting'], c['user_id'], body, fid))
    r = db.one("""SELECT m.message_id, m.body, m.file_id, m.created_at, u.user_id, u.name, u.avatar_color FROM meeting_messages m
                  JOIN users u ON u.user_id = m.user_id WHERE m.message_id = %s""", (mid,))
    socketio.emit('meeting_chat', _chat_out(r), to=f"meet:{c['meeting']}")
    from . import teamsettings
    teamsettings.event(c['meeting'], c['user_id'], 'chat', 'file' if fid else None)
    return {'ok': True}


@socketio.on('raise_hand')
def on_raise_hand(data):
    c, p = _me_in_meeting()
    if not p:
        return
    target = (data or {}).get('sid') or request.sid
    with _lock:
        tp = _participants.get(c['meeting'], {}).get(target)
        if not tp or (target != request.sid and not c.get('owner')):
            return                                   # only the instructor can lower someone else's hand
        tp['hand'] = bool((data or {}).get('up')) if target == request.sid else False
        out = _public(tp)
    socketio.emit('participant_updated', out, to=f"meet:{c['meeting']}")
    if target == request.sid and out['hand']:
        from . import teamsettings
        teamsettings.event(c['meeting'], p['userId'], 'hand')


@socketio.on('media_state')
def on_media_state(data):
    c, p = _me_in_meeting()
    if not p or not isinstance(data, dict):
        return
    from . import camera
    refused, not_allowed = [], None
    with _lock:
        for k in ('mic', 'cam', 'screen'):
            if k in data:
                on = bool(data[k])
                if on and k in ('mic', 'cam') and p.get(k + 'Locked'):
                    refused.append(k)            # the teacher turned it off: stays off until they allow it
                    on = False
                p[k] = on
                if k == 'cam':
                    not_allowed = camera.on_media_state(c['meeting'], p, on)
        out = _public(p)
    for k in refused:
        emit('media_control', {'kind': k, 'on': False, 'by': 'Your teacher', 'again': True})
    if not_allowed:
        with _lock:
            p['camRequired'] = True
        emit('camera_required', dict(not_allowed, at=time.strftime('%Y-%m-%dT%H:%M:%S')))
    if 'cam' in data:
        camera.refresh(c['meeting'], p)
    socketio.emit('participant_updated', out, to=f"meet:{c['meeting']}", include_self=False)


@socketio.on('media_control')
def on_media_control(data):
    """The class teacher turns one student's microphone or camera off (at once, and locked until they allow it),
    or allows it again and asks the student to turn it back on (the student taps to accept: EDUWatch never switches
    a camera or microphone on without the person's action)."""
    c, p = _me_in_meeting()
    if not p or not c.get('owner') or not isinstance(data, dict):
        return {'ok': False, 'error': 'Only the class teacher can do that.'}
    sid = c['meeting']
    owner = db.one('SELECT 1 FROM sessions s JOIN teams t ON t.team_id = s.team_id WHERE s.session_id = %s AND t.owner_id = %s',
                   (sid, c['user_id']))
    if not owner:
        return {'ok': False, 'error': 'Only the class teacher can do that.'}
    kind, on = data.get('kind'), bool(data.get('on'))
    try:
        target = int(data.get('userId'))
    except (TypeError, ValueError):
        return {'ok': False, 'error': 'Unknown student.'}
    if kind not in ('mic', 'cam'):
        return {'ok': False, 'error': 'Unknown device.'}
    updates, targets = [], []
    with _lock:
        locks = _media_locks.setdefault(sid, {}).setdefault(target, {})
        locks[kind] = not on
        for osid, op in _participants.get(sid, {}).items():
            if op['userId'] == target and op['role'] == 'student':
                op[kind + 'Locked'] = not on
                if not on:
                    op[kind] = False
                targets.append(osid)
                updates.append(_public(op))
    if not targets:
        return {'ok': False, 'error': 'That student is not in the meeting.'}
    for osid in targets:
        socketio.emit('media_control', {'kind': kind, 'on': on, 'by': p['name']}, to=osid)
    if kind == 'cam':
        from . import camera
        with _lock:
            tps = [op for op in _participants.get(sid, {}).values() if op['userId'] == target and op['role'] == 'student']
        for op in tps:
            camera.refresh(sid, op)
    for u in updates:
        socketio.emit('participant_updated', u, to=f'meet:{sid}')
    from . import teamsettings
    teamsettings.event(sid, target, 'media_control', f"{kind} {'allowed' if on else 'turned off'} by teacher")
    return {'ok': True}


@socketio.on('reaction')
def on_reaction(data):
    c, p = _me_in_meeting()
    emoji = (data or {}).get('emoji')
    if p and emoji in REACTIONS:
        socketio.emit('reaction', {'sid': request.sid, 'userId': p['userId'], 'name': p['name'], 'emoji': emoji},
                      to=f"meet:{c['meeting']}")
        from . import teamsettings
        teamsettings.event(c['meeting'], p['userId'], 'reaction', emoji)


@socketio.on('mute_all')
def on_mute_all(_data=None):
    c, p = _me_in_meeting()
    if p and c.get('owner'):
        emit('mute_request', {'by': p['name']}, to=f"meet:{c['meeting']}", include_self=False)


# ---------- peer-to-peer WebRTC signalling (when LiveKit is not configured) ----------
@socketio.on('webrtc_signal')
def on_signal(data):
    c, p = _me_in_meeting()
    if not p or not isinstance(data, dict):
        return
    target = data.get('to')
    with _lock:
        tp = _participants.get(c['meeting'], {}).get(target)
    if not tp:
        return
    if tp['role'] == p['role'] == 'student':
        from . import classroom
        if not classroom.settings_for(c['meeting']).get('peerVideo', True):
            return                               # the teacher turned off: students see each other
    payload = data.get('data')
    if not isinstance(payload, dict) or payload.get('type') not in ('offer', 'answer', 'candidate'):
        return
    socketio.emit('webrtc_signal', {'from': request.sid, 'userId': p['userId'], 'data': payload}, to=target)


# ----------------------------------------------------------------------
# Frame ingestion → vision engine
# ----------------------------------------------------------------------
@socketio.on('frame')
def on_frame(data):
    sid = request.sid
    c = _clients.get(sid)
    if not c or c['role'] != 'student' or not c['meeting']:
        return
    image = data.get('image') if isinstance(data, dict) else data
    if not isinstance(image, (bytes, bytearray)) or len(image) > 600_000:
        return
    if not monitoring_active(c['meeting']):
        return {'paused': True}
    with _lock:
        me = _participants.get(c['meeting'], {}).get(sid)
        if me:
            me['camSeen'] = time.time()              # a frame is also a sign of life from the camera
        if me and (not me.get('cam', True) or me.get('camStatus') not in (None, 'active')):
            return {'cameraOff': True}           # an off or unavailable camera: never score its frames as "absent"
        if sid in _busy or sid not in _monitors:
            return                               # drop frames while the previous one is analysed
        _busy.add(sid)
    sharp = data.get('sharp') if isinstance(data, dict) else None
    _pool.submit(_analyse, sid, c['meeting'], c['user_id'], bytes(image), sharp if isinstance(sharp, bool) else None)


_sched_cache = {}      # session_id → (checked_at, in_schedule)


def monitoring_active(session_id):
    """Instructor's monitoring switch, and (optionally) only during the team's weekly class times."""
    import time as _t
    from . import classroom
    st = classroom.settings_for(session_id)
    if not st.get('monitoring', True):
        return False
    if st.get('scheduledOnly') and st.get('teamId'):
        hit = _sched_cache.get(session_id)
        if not hit or _t.time() - hit[0] > 60:
            from . import teamsettings
            with _app.app_context():
                hit = _sched_cache[session_id] = (_t.time(), teamsettings.in_schedule(st['teamId']))
        return hit[1]
    return True


def _analyse(sid, session_id, student_id, image, sharp=None):
    try:
        monitor = _monitors.get(sid)
        if monitor is None:
            return
        result = monitor.process(image, sharp=sharp)
        if result is None:
            return
        with _app.app_context():
            c = _clients.get(sid)
            if not c or c['meeting'] != session_id:
                return
            alerts = services.record_window(session_id, student_id, result)
        socketio.emit('status', {
            'studentId': student_id, 'status': result.status, 'attention': result.attention, 'ear': result.ear,
            'yaw': result.yaw, 'gaze': result.gaze, 'faces': result.faces, 'verified': result.verified,
            'similarity': result.similarity, 'calibrated': result.calibrated, 'confidence': result.confidence,
            'movement': result.movement, 'highMovement': result.high_movement,
            'objects': [o['name'] for o in result.objects]}, to=f'monitor:{session_id}')
        # Students are not told their own classification (present / distracted / sleeping / absent) or attention:
        # that is for the teacher only. They only learn that the attendance check is running.
        socketio.emit('notice', {'monitoring': True}, to=sid)
        for a in alerts:
            socketio.emit('alert', a, to=f'monitor:{session_id}')
        from . import classroom
        with _app.app_context():
            classroom.nudge_check(sid, session_id, result.status)
    except Exception:  # noqa: BLE001 — one bad frame must not stop monitoring
        log.exception('frame analysis failed')
    finally:
        with _lock:
            _busy.discard(sid)
