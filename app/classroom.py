"""
Classroom features on top of the real-time layer — no third-party services:

  • Media relay   When a direct (peer-to-peer) WebRTC connection between two browsers fails
                  (home routers, mobile data), each browser asks EDUWatch to relay the other
                  side's camera and microphone over the same Socket.IO connection it already uses.
                  Video = JPEG frames, audio = 16 kHz µ-law, both fanned out by this server.
  • Screen share  Anyone allowed (instructor always; students when the instructor allows it)
                  shares their screen; frames are relayed to everyone, only when the picture changes.
  • Whiteboard    Collaborative drawing (vector operations), saved with the meeting.
  • Polls         Live polls / quick quizzes with results.
  • Settings      Instructor controls: students may share / draw, focus nudges.
  • Nudges        Gentle reminder to a student who has been distracted or sleeping for a while.
"""
import json
import time

from flask import request, session

from . import db, socketio
from .realtime import _app_ref, _lock, _me_in_meeting, _participants

_relay = {}        # session_id → {sender_sid: set(receiver_sids)}
_screen = {}       # session_id → {'sid','userId','name','last': bytes|None}
_settings = {}     # session_id → {'allowShare','allowDraw','nudges'}
_boards = {}       # session_id → {'on': bool, 'ops': [...], 'board_id': int|None}
_nudge = {}        # socket sid → {'since': t|None, 'last': t}

MAX_VIDEO, MAX_AUDIO, MAX_SCREEN = 300_000, 20_000, 900_000
MAX_OPS = 5000
TOOLS = {'pen', 'hl', 'line', 'rect', 'ellipse', 'arrow', 'text'}


def _cfg():
    return _app_ref()['app'].config


# ============================================================================ hooks from realtime
def settings_for(session_id):
    with _lock:
        s = _settings.get(session_id)
    if s is None:
        from . import teamsettings
        row = db.one('''SELECT team_id, allow_student_share, allow_student_draw, nudges, monitoring_enabled, allow_student_cam,
                               allow_student_mic, audio_analysis, allow_student_record, students_see_each_other FROM sessions WHERE session_id = %s''', (session_id,))
        ts = teamsettings.get(row['team_id']) if row else dict(teamsettings.DEFAULTS)
        s = {'allowShare': bool(row and row['allow_student_share']), 'allowDraw': bool(row and row['allow_student_draw']),
             'nudges': bool(row and row['nudges']), 'monitoring': bool(row is None or row['monitoring_enabled']),
             'allowCam': bool(row is None or row['allow_student_cam']), 'allowMic': bool(row is None or row['allow_student_mic']),
             'audio': bool(row is None or row['audio_analysis']),
             'allowRecord': bool(row is None or row['allow_student_record']),
             'peerVideo': bool(row is None or row['students_see_each_other']),
             'audioSensitivity': ts['audio_sensitivity'], 'audioTeacher': bool(ts['analyze_teacher_audio']),
             'audioStudent': bool(ts['analyze_student_audio']), 'audioNoise': bool(ts['detect_noise']),
             'yolo': bool(ts['yolo_enabled']), 'yoloConfidence': ts['yolo_confidence'], 'phoneConfidence': ts['phone_confidence'],
             'scheduledOnly': bool(ts['monitor_only_scheduled']), 'teamId': row['team_id'] if row else None}
        with _lock:
            _settings[session_id] = s
    return s


def board_for(session_id):
    with _lock:
        b = _boards.get(session_id)
    if b is None:
        row = db.one('SELECT board_id, data FROM whiteboards WHERE session_id = %s', (session_id,))
        b = {'on': False, 'ops': json.loads(row['data']) if row and row['data'] else [], 'board_id': row['board_id'] if row else None}
        with _lock:
            _boards.setdefault(session_id, b)
            b = _boards[session_id]
    return b


def join_state(session_id, sid):
    """Extra state sent to someone joining a meeting."""
    cfg = _cfg()
    with _lock:
        scr = _screen.get(session_id)
        screen = {'sid': scr['sid'], 'userId': scr['userId'], 'name': scr['name']} if scr else None
    b = board_for(session_id)
    return {
        'settings': settings_for(session_id),
        'screen': screen,
        'board': {'on': b['on'], 'ops': b['ops']},
        'polls': polls_for(session_id, session.get('user_id')),
        'media': {'mode': cfg['MEDIA_MODE'], 'p2pTimeout': cfg['P2P_TIMEOUT_SECONDS'], 'quality': cfg['RELAY_QUALITY']},
    }


def after_join(session_id, sid):
    """Send the last screen-share frame so a late joiner sees it at once (after their page is ready)."""
    time.sleep(1.5)
    with _lock:
        scr = _screen.get(session_id)
        last = scr and scr.get('last')
        who = scr and scr['sid']
    if last and who != sid:
        socketio.emit('screen_frame', {'from': who, 'img': last}, to=sid)


def on_leave(session_id, sid):
    notify = []
    with _lock:
        rel = _relay.get(session_id, {})
        rel.pop(sid, None)
        for sender, subs in rel.items():
            if sid in subs:
                subs.discard(sid)
                notify.append((sender, len(subs)))
        scr = _screen.get(session_id)
        stopped = scr and scr['sid'] == sid
        if stopped:
            _screen.pop(session_id, None)
        _nudge.pop(sid, None)
    for sender, n in notify:
        socketio.emit('relay_demand', {'cam': n}, to=sender)
    if stopped:
        socketio.emit('screen_state', {'on': False, 'sid': sid}, to=f'meet:{session_id}')


def on_close(session_id):
    b = None
    with _lock:
        _relay.pop(session_id, None)
        _screen.pop(session_id, None)
        _settings.pop(session_id, None)
        b = _boards.pop(session_id, None)
    if b and b['ops']:
        _save_board(session_id, b)


def nudge_check(sid, session_id, status):
    """Called after each analysis window of a student."""
    cfg = _cfg()
    limit = cfg['NUDGE_SECONDS']
    if not limit or not settings_for(session_id)['nudges']:
        return
    now = time.time()
    with _lock:
        st = _nudge.setdefault(sid, {'since': None, 'last': 0})
        if status in ('distracted', 'sleeping'):
            st['since'] = st['since'] or now
            due = now - st['since'] >= limit and now - st['last'] >= max(60, limit * 2)
            if due:
                st['last'] = now
        else:
            st['since'] = None
            due = False
    if due:
        socketio.emit('nudge', {'manual': False}, to=sid)      # no classification is sent to the student


# ============================================================================ media relay
def _pair_allowed(a, b, session_id):
    """Media flows between the instructor and students, and between students unless the teacher turned that off
    (meeting option "Students see each other", for very large classes or slow connections)."""
    if a['role'] == 'instructor' or b['role'] == 'instructor':
        return True
    return bool(settings_for(session_id).get('peerVideo', True))


@socketio.on('relay_sub')
def on_relay_sub(data):
    """A receiver asks for (or stops) another participant's camera+mic through the server."""
    c, me = _me_in_meeting()
    if not me or not isinstance(data, dict):
        return {'ok': False}
    sender = data.get('to')
    on = bool(data.get('on', True))
    sid = c['meeting']
    with _lock:
        other = _participants.get(sid, {}).get(sender)
        if not other or not _pair_allowed(me, other, sid):
            return {'ok': False}
        subs = _relay.setdefault(sid, {}).setdefault(sender, set())
        (subs.add if on else subs.discard)(request.sid)
        n = len(subs)
    socketio.emit('relay_demand', {'cam': n}, to=sender)
    return {'ok': True}


def _fanout(event, payload_key, data, limit):
    c, me = _me_in_meeting()
    if not me or not isinstance(data, dict):
        return False
    blob = data.get(payload_key)
    if not isinstance(blob, (bytes, bytearray)) or len(blob) > limit:
        return False
    with _lock:
        subs = list(_relay.get(c['meeting'], {}).get(request.sid, ()))
    if not subs:
        return False
    out = {'from': request.sid, 'userId': me['userId'], payload_key: bytes(blob)}
    if event == 'rv':
        out['w'], out['h'] = int(data.get('w') or 0), int(data.get('h') or 0)
    for s in subs:
        socketio.emit(event, out, to=s)
    return True


@socketio.on('rv')
def on_relay_video(data):
    return _fanout('rv', 'img', data, MAX_VIDEO)            # ack = backpressure for the sender


@socketio.on('ra')
def on_relay_audio(data):
    _fanout('ra', 'pcm', data, MAX_AUDIO)


# ============================================================================ screen share
@socketio.on('screen_start')
def on_screen_start(_data=None):
    c, me = _me_in_meeting()
    if not me:
        return {'ok': False}
    sid = c['meeting']
    if not me.get('isOwner') and not settings_for(sid)['allowShare']:
        return {'ok': False, 'error': 'The instructor has turned off screen sharing for students.'}
    with _lock:
        cur = _screen.get(sid)
        if cur and cur['sid'] != request.sid and not me.get('isOwner'):
            return {'ok': False, 'error': f"{cur['name']} is already presenting."}
        replaced = cur['sid'] if cur and cur['sid'] != request.sid else None
        _screen[sid] = {'sid': request.sid, 'userId': me['userId'], 'name': me['name'], 'last': None}
    from . import teamsettings
    teamsettings.event(sid, me['userId'], 'screen_share')
    with _lock:
        me['screen'] = True
    if replaced:
        socketio.emit('screen_stop_request', {'by': me['name']}, to=replaced)
    socketio.emit('screen_state', {'on': True, 'sid': request.sid, 'userId': me['userId'], 'name': me['name']}, to=f'meet:{sid}')
    return {'ok': True}


@socketio.on('screen_frame')
def on_screen_frame(data):
    c, me = _me_in_meeting()
    if not me or not isinstance(data, dict):
        return False
    blob = data.get('img')
    if not isinstance(blob, (bytes, bytearray)) or len(blob) > MAX_SCREEN:
        return False
    sid = c['meeting']
    with _lock:
        cur = _screen.get(sid)
        if not cur or cur['sid'] != request.sid:
            return False
        cur['last'] = bytes(blob)
    socketio.emit('screen_frame', {'from': request.sid, 'img': bytes(blob)}, to=f'meet:{sid}', skip_sid=request.sid)
    return True


@socketio.on('screen_stop')
def on_screen_stop(_data=None):
    c, me = _me_in_meeting()
    if not me:
        return
    sid = c['meeting']
    with _lock:
        cur = _screen.get(sid)
        if not cur or (cur['sid'] != request.sid and not me.get('isOwner')):
            return
        who = cur['sid']
        _screen.pop(sid, None)
        me['screen'] = False
    if who != request.sid:
        socketio.emit('screen_stop_request', {'by': me['name']}, to=who)
    socketio.emit('screen_state', {'on': False, 'sid': who}, to=f'meet:{sid}')


# ============================================================================ meeting settings + manual nudge
def apply_settings(sid, data, user_id, actor_name):
    """Change live meeting settings (from the meeting or the Control center); audited and pushed to everyone."""
    before = settings_for(sid)
    s = dict(before)
    for k in ('allowShare', 'allowDraw', 'nudges', 'monitoring', 'allowCam', 'allowMic', 'audio', 'allowRecord', 'peerVideo'):
        if k in data:
            s[k] = bool(data[k])
    db.execute('''UPDATE sessions SET allow_student_share = %s, allow_student_draw = %s, nudges = %s, monitoring_enabled = %s,
                  allow_student_cam = %s, allow_student_mic = %s, audio_analysis = %s, allow_student_record = %s,
                  students_see_each_other = %s WHERE session_id = %s''',
               (int(s['allowShare']), int(s['allowDraw']), int(s['nudges']), int(s['monitoring']), int(s['allowCam']),
                int(s['allowMic']), int(s['audio']), int(s['allowRecord']), int(s['peerVideo']), sid))
    changed = {k: [before[k], s[k]] for k in s if before.get(k) != s[k]}
    if changed:
        from . import teamsettings
        teamsettings.audit(user_id, 'meeting_settings_changed', 'session', sid, changed)
    stop = None
    with _lock:
        _settings[sid] = s
        if before.get('peerVideo', True) and not s['peerVideo']:      # stop relaying student video to students
            room = _participants.get(sid, {})
            for sender, subs in _relay.get(sid, {}).items():
                if (room.get(sender) or {}).get('role') == 'student':
                    subs.difference_update({x for x in subs if (room.get(x) or {}).get('role') == 'student'})
        cur = _screen.get(sid)
        if cur and not s['allowShare']:
            who = _participants.get(sid, {}).get(cur['sid'])
            if who and who['role'] == 'student':
                stop = cur['sid']
                _screen.pop(sid, None)
    socketio.emit('settings', s, to=f'meet:{sid}')
    if before.get('allowRecord', True) and not s['allowRecord']:
        socketio.emit('recording_stop_request', {'by': actor_name}, to=f'meet:{sid}')   # students' recordings are saved and stopped
    if stop:
        socketio.emit('screen_stop_request', {'by': actor_name}, to=stop)
        socketio.emit('screen_state', {'on': False, 'sid': stop}, to=f'meet:{sid}')
    return s


def refresh_team_settings(team_id):
    """Team settings changed in the Control center: reload them for that team's live meetings."""
    live = db.query("SELECT session_id FROM sessions WHERE team_id = %s AND status = 'live'", (team_id,))
    for r in live:
        with _lock:
            _settings.pop(r['session_id'], None)
        socketio.emit('settings', settings_for(r['session_id']), to=f"meet:{r['session_id']}")


@socketio.on('meeting_settings')
def on_settings(data):
    c, me = _me_in_meeting()
    if not me or not me.get('isOwner') or not isinstance(data, dict):
        return {'ok': False}
    s = apply_settings(c['meeting'], data, c['user_id'], me['name'])
    return {'ok': True, 'settings': s}


@socketio.on('nudge_student')
def on_nudge_student(data):
    c, me = _me_in_meeting()
    if not me or not me.get('isOwner'):
        return {'ok': False}
    uid = int((data or {}).get('userId') or 0)
    with _lock:
        targets = [s for s, p in _participants.get(c['meeting'], {}).items() if p['userId'] == uid and p['role'] == 'student']
    for t in targets:
        socketio.emit('nudge', {'manual': True, 'by': me['name']}, to=t)
    return {'ok': bool(targets)}


# ============================================================================ whiteboard
def _can_draw(session_id, me):
    return me.get('isOwner') or settings_for(session_id)['allowDraw']


def _valid_op(op):
    if not isinstance(op, dict) or not isinstance(op.get('id'), str) or len(op['id']) > 40:
        return False
    t = op.get('t')
    if t == 'clear' or t == 'remove':
        return True
    if op.get('tool') not in TOOLS:
        return False
    pts = op.get('pts')
    if not isinstance(pts, list) or len(pts) > 4000 or not all(isinstance(v, (int, float)) for v in pts):
        return False
    if op['tool'] == 'text' and (not isinstance(op.get('text'), str) or len(op['text']) > 300):
        return False
    return isinstance(op.get('color'), str) and len(op['color']) <= 9 and isinstance(op.get('size'), (int, float))


def _save_board(session_id, b):
    data = json.dumps(b['ops'][-MAX_OPS:], separators=(',', ':'))
    if b.get('board_id'):
        db.execute('UPDATE whiteboards SET data = %s, updated_at = NOW() WHERE board_id = %s', (data, b['board_id']))
    else:
        s = db.one('SELECT team_id, title, created_by FROM sessions WHERE session_id = %s', (session_id,))
        if s:
            b['board_id'] = db.execute('INSERT INTO whiteboards (team_id, session_id, created_by, title, data) VALUES (%s,%s,%s,%s,%s)',
                                       (s['team_id'], session_id, s['created_by'], f"Whiteboard — {s['title']}"[:200], data))


@socketio.on('wb_open')
def on_wb_open(data):
    c, me = _me_in_meeting()
    if not me or not me.get('isOwner'):
        return {'ok': False}
    sid = c['meeting']
    b = board_for(sid)
    with _lock:
        b['on'] = bool((data or {}).get('on', True))
    socketio.emit('wb_state', {'on': b['on'], 'ops': b['ops']}, to=f'meet:{sid}')
    return {'ok': True}


@socketio.on('wb_op')
def on_wb_op(data):
    c, me = _me_in_meeting()
    op = (data or {}).get('op')
    if not me or not _can_draw(c['meeting'], me) or not _valid_op(op):
        return {'ok': False}
    sid = c['meeting']
    b = board_for(sid)
    op = dict(op, by=me['userId'])
    with _lock:
        if op.get('t') == 'clear':
            if not me.get('isOwner'):
                return {'ok': False}
            b['ops'] = []
        elif op.get('t') == 'remove':
            ids = set(op.get('ids') or [])
            if not me.get('isOwner'):                      # students may only remove their own drawings
                ids = {o['id'] for o in b['ops'] if o['id'] in ids and o.get('by') == me['userId']}
            b['ops'] = [o for o in b['ops'] if o['id'] not in ids]
            op['ids'] = sorted(ids)
        else:
            if len(b['ops']) >= MAX_OPS:
                return {'ok': False, 'error': 'The whiteboard is full. Clear it to continue.'}
            b['ops'].append(op)
    socketio.emit('wb_op', {'op': op}, to=f'meet:{sid}', skip_sid=request.sid)
    _save_board(sid, b)
    return {'ok': True}


@socketio.on('wb_live')
def on_wb_live(data):
    c, me = _me_in_meeting()
    op = (data or {}).get('op')
    if me and _can_draw(c['meeting'], me) and _valid_op(op):
        socketio.emit('wb_live', {'op': op}, to=f"meet:{c['meeting']}", skip_sid=request.sid)


# ============================================================================ polls
def _poll_out(p, uid=None, with_results=False):
    out = {'id': p['poll_id'], 'question': p['question'], 'options': json.loads(p['options']), 'open': bool(p['is_open']),
           'correct': p['correct_index'] if (with_results or not p['is_open']) else None}
    if uid:
        v = db.one('SELECT option_index FROM poll_votes WHERE poll_id = %s AND user_id = %s', (p['poll_id'], uid))
        out['myVote'] = v['option_index'] if v else None
    if with_results or not p['is_open']:
        out['counts'] = poll_counts(p['poll_id'], len(out['options']))
    return out


def poll_counts(poll_id, n):
    counts = [0] * n
    for r in db.query('SELECT option_index, COUNT(*) AS c FROM poll_votes WHERE poll_id = %s GROUP BY option_index', (poll_id,)):
        if r['option_index'] < n:
            counts[r['option_index']] = int(r['c'])
    return counts


def polls_for(session_id, uid):
    role = session.get('role')
    rows = db.query('SELECT * FROM polls WHERE session_id = %s ORDER BY poll_id', (session_id,))
    return [_poll_out(p, uid, with_results=role == 'instructor') for p in rows]


@socketio.on('poll_create')
def on_poll_create(data):
    c, me = _me_in_meeting()
    if not me or not me.get('isOwner') or not isinstance(data, dict):
        return {'ok': False}
    q = ' '.join(str(data.get('question') or '').split())[:300]
    opts = [' '.join(str(o).split())[:120] for o in (data.get('options') or []) if str(o).strip()][:6]
    correct = data.get('correct')
    correct = int(correct) if isinstance(correct, int) and 0 <= correct < len(opts) else None
    if len(q) < 2 or len(opts) < 2:
        return {'ok': False, 'error': 'Write a question and at least two options.'}
    pid = db.execute('INSERT INTO polls (session_id, created_by, question, options, correct_index) VALUES (%s,%s,%s,%s,%s)',
                     (c['meeting'], me['userId'], q, json.dumps(opts), correct))
    p = db.one('SELECT * FROM polls WHERE poll_id = %s', (pid,))
    socketio.emit('poll', _poll_out(p), to=f"meet:{c['meeting']}")
    return {'ok': True, 'poll': _poll_out(p, with_results=True)}


@socketio.on('poll_vote')
def on_poll_vote(data):
    c, me = _me_in_meeting()
    if not me or not isinstance(data, dict):
        return {'ok': False}
    p = db.one('SELECT * FROM polls WHERE poll_id = %s AND session_id = %s', (data.get('pollId'), c['meeting']))
    try:
        idx = int(data.get('option'))
    except (TypeError, ValueError):
        return {'ok': False}
    if not p or not p['is_open'] or not 0 <= idx < len(json.loads(p['options'])):
        return {'ok': False, 'error': 'This poll is closed.'}
    db.execute("""INSERT INTO poll_votes (poll_id, user_id, option_index) VALUES (%s,%s,%s)
                  ON DUPLICATE KEY UPDATE option_index = VALUES(option_index), voted_at = NOW()""", (p['poll_id'], me['userId'], idx))
    from . import teamsettings
    teamsettings.event(c['meeting'], me['userId'], 'poll_vote', f"poll {p['poll_id']}")
    socketio.emit('poll_results', _poll_out(p, with_results=True), to=f"monitor:{c['meeting']}")
    return {'ok': True}


@socketio.on('poll_close')
def on_poll_close(data):
    c, me = _me_in_meeting()
    if not me or not me.get('isOwner'):
        return {'ok': False}
    n = db.run('UPDATE polls SET is_open = 0, closed_at = NOW() WHERE poll_id = %s AND session_id = %s AND is_open = 1',
               ((data or {}).get('pollId'), c['meeting']))
    p = db.one('SELECT * FROM polls WHERE poll_id = %s', ((data or {}).get('pollId'),))
    if n and p:
        socketio.emit('poll_closed', _poll_out(p, with_results=True), to=f"meet:{c['meeting']}")
    return {'ok': bool(n)}
