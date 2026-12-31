"""
Classroom camera (room mode) — server side.

The class instructor can open the meeting on a second device placed in a physical classroom and
choose "Use this device as the classroom camera". That device:
  • is not a normal participant (no video call tiles); it sends one room frame per second,
  • is analysed by vision.room.RoomMonitor (YOLOv8 people + tracking + face attention),
  • sends the room microphone's sound levels to the audio module (source = 'room').

The instructor's monitor receives 'room_status' (counts, per-person states, boxes) and
'room_preview' (the latest frame) so the live classroom feed can be watched where authorised.
Recognised students get attendance and engagement records (source = 'room').
"""
import json
import logging

from flask import request

from . import db, realtime, services, socketio, vision
from .realtime import _app_ref, _lock

log = logging.getLogger(__name__)

_rooms = {}        # socket sid → {'session_id', 'user_id', 'monitor', 'team_id', 'names'}
_busy = set()
_present = {}      # (session_id, student_id) → seconds already credited (for attendance)

MAX_ROOM_FRAME = 900_000
STATE_TO_STATUS = {'attentive': 'present', 'distracted': 'distracted'}


def is_room(sid):
    return sid in _rooms


def room_sids(session_id):
    with _lock:
        return [s for s, r in _rooms.items() if r['session_id'] == session_id]


def join(sid, client, session_id, session_row):
    from flask_socketio import join_room
    from . import classroom, teamsettings
    from .vision.room import RoomMonitor
    app = _app_ref()['app']
    team_id = session_row['team_id']
    students = db.query("""SELECT u.user_id, u.name, st.roll_no FROM team_members tm JOIN users u ON u.user_id = tm.user_id
                           JOIN students st ON st.student_id = u.user_id WHERE tm.team_id = %s AND tm.role = 'member'""", (team_id,))
    names = {r['user_id']: {'name': r['name'], 'roll': r['roll_no']} for r in students}
    cfg = vision.engine_config(app.config, teamsettings.get(team_id))
    monitor = RoomMonitor(cfg, faces=vision.faces(), detector=vision.detector(), candidates=names.keys())
    with _lock:
        client['meeting'] = session_id
        _rooms[sid] = {'session_id': session_id, 'user_id': client['user_id'], 'monitor': monitor, 'team_id': team_id,
                       'names': names}
    join_room(f'meet:{session_id}')
    join_room(f'monitor:{session_id}')
    teamsettings.audit(client['user_id'], 'room_camera_started', 'session', session_id)
    socketio.emit('room_device', {'online': True, 'sid': sid}, to=f'monitor:{session_id}')
    det = vision.detector()
    return {'ok': True, 'room': True, 'fps': app.config['ROOM_FPS'], 'settings': classroom.settings_for(session_id),
            'yolo': bool(det and det.ready), 'students': len(names),
            'audioSeconds': app.config['AUDIO_REPORT_SECONDS']}


def leave(sid, session_id=None):
    with _lock:
        r = _rooms.pop(sid, None)
        _busy.discard(sid)
    if r:
        socketio.emit('room_device', {'online': False, 'sid': sid}, to=f"monitor:{r['session_id']}")


def on_close(session_id):
    with _lock:
        for sid in [s for s, r in _rooms.items() if r['session_id'] == session_id]:
            _rooms.pop(sid, None)
        for k in [k for k in _present if k[0] == session_id]:
            _present.pop(k, None)


@socketio.on('room_frame')
def on_room_frame(data):
    sid = request.sid
    with _lock:
        r = _rooms.get(sid)
    if not r:
        return {'ok': False}
    image = data.get('image') if isinstance(data, dict) else data
    if not isinstance(image, (bytes, bytearray)) or len(image) > MAX_ROOM_FRAME:
        return {'ok': False}
    from .realtime import monitoring_active
    if not monitoring_active(r['session_id']):
        return {'ok': True, 'paused': True}
    with _lock:
        if sid in _busy:
            return {'ok': True, 'skipped': True}
        _busy.add(sid)
    realtime._pool.submit(_analyse, sid, bytes(image))
    return {'ok': True}


def _analyse(sid, image):
    app = _app_ref()['app']
    try:
        with _lock:
            r = _rooms.get(sid)
        if not r:
            return
        res = r['monitor'].process(image)
        session_id = r['session_id']
        boxes = [dict(b, name=r['names'].get(b['studentId'], {}).get('name')) for b in r['monitor'].last_boxes]
        w, h = r['monitor'].size
        socketio.emit('room_preview', {'img': image, 'boxes': boxes, 'w': w, 'h': h}, to=f'monitor:{session_id}')
        if res is None:
            return
        with app.app_context():
            _store(session_id, r, res)
        tracks = [dict(t, name=r['names'].get(t['studentId'], {}).get('name'),
                       roll=r['names'].get(t['studentId'], {}).get('roll')) for t in res.tracks]
        socketio.emit('room_status', {'detected': res.detected, 'attentive': res.attentive, 'distracted': res.distracted,
                                      'unknown': res.unknown, 'confidence': res.confidence, 'objects': res.objects,
                                      'tracks': tracks}, to=f'monitor:{session_id}')
        socketio.emit('room_self', {'detected': res.detected, 'attentive': res.attentive, 'distracted': res.distracted,
                                    'unknown': res.unknown}, to=sid)
    except Exception:  # noqa: BLE001 — one bad frame must not stop the room camera
        log.exception('room frame analysis failed')
    finally:
        with _lock:
            _busy.discard(sid)


def _store(session_id, r, res):
    from . import teamsettings
    db.execute("""INSERT INTO room_summaries (session_id, detected, attentive, distracted, unknown, confidence, objects)
                  VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (session_id, res.detected, res.attentive, res.distracted, res.unknown, res.confidence,
                json.dumps(res.objects)[:255] if res.objects else None))
    for t in res.tracks:
        db.execute("""INSERT INTO room_observations (session_id, track_id, student_id, state, confidence, movement, high_movement, phone)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (session_id, t['track'], t['studentId'], t['state'], t['confidence'], t['movement'],
                    int(t['highMovement']), int(t['phone'])))
        sid = t['studentId']
        if sid:
            key = (session_id, sid)
            if key not in _present:
                services.mark_joined(session_id, sid)
                _present[key] = 0
            status = STATE_TO_STATUS.get(t['state'])
            if status:
                score = round(100.0 * t['confidence'], 1) if status == 'present' else 30.0
                db.execute("""INSERT INTO engagement_records (session_id, student_id, status, attention_score, identity_similarity,
                                                              movement, confidence, source)
                              VALUES (%s,%s,%s,%s,%s,%s,%s,'room')""",
                           (session_id, sid, status, score, t['similarity'], t['movement'], t['confidence']))
            db.execute('UPDATE attendance SET present_seconds = present_seconds + %s, face_verified = 1 '
                       'WHERE session_id = %s AND student_id = %s', (int(round(res.seconds)), session_id, sid))
            services.recompute_attendance(session_id, sid)
            if t['phone']:
                teamsettings.event(session_id, sid, 'object', 'cell phone (classroom camera)', t['confidence'])
            if t['highMovement']:
                teamsettings.event(session_id, sid, 'movement', 'classroom camera')
    for name, n in res.objects.items():
        if name == 'cell phone' and not any(t['phone'] and t['studentId'] for t in res.tracks):
            teamsettings.event(session_id, None, 'object', f'{name} in classroom ({n} frames)')
