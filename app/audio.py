"""
Audio intelligence — speech, noise and silence measurement without storing any sound.

Every participant's browser analyses its own microphone (Web Audio, see static/js/audiometer.js):
every 100 ms it measures the level (dBFS), how much energy lies in the speech band
(300–3400 Hz) and how noise-like the spectrum is (spectral flatness), and classifies the moment as
speech, noise or silence (voice activity detection with a short hang-over). Every few seconds it
sends a summary ('audio_stats'); only numbers are sent, never audio.

Who is speaking is known from whose device measured it:
  • the instructor's device → teacher speech
  • a student's device      → that student's speech
  • the classroom camera    → room speech; the part that happens while the instructor's own
                              device detects no speech is counted as student speech in the room
EDUWatch does not identify people from their voice.

Controls (per team, Control center; and per meeting): analysis on/off, sensitivity, and separate
switches for teacher audio, student audio and background-noise detection.
"""
import threading
import time

from flask import request

from . import db, socketio
from .realtime import _clients

_totals = {}      # session_id → {'teacher','students','room_students','noise','loud','silence', 'users': {uid: speech}}
_teacher_recent = {}   # session_id → list of (time, speech_seconds, window_seconds) from the instructor's device
_last_speech = {}      # session_id → time any source last reported speech
_cool = {}             # (session_id, kind) → time of the last noise/silence event
_tlock = threading.Lock()

NUM_KEYS = ('speech', 'noise', 'silence', 'loud', 'muted', 'seconds')


def _num(v, lo, hi):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def totals(session_id):
    """Live totals for a meeting (loaded from the database the first time)."""
    with _tlock:
        t = _totals.get(session_id)
    if t is None:
        rows = db.query("""SELECT source, user_id, SUM(speech_seconds) sp, SUM(COALESCE(student_speech_seconds,0)) ss,
                                  SUM(noise_seconds) ns, SUM(loud_seconds) ls, SUM(silence_seconds) si
                             FROM audio_stats WHERE session_id = %s GROUP BY source, user_id""", (session_id,))
        t = {'teacher': 0.0, 'students': 0.0, 'room_students': 0.0, 'noise': 0.0, 'loud': 0.0, 'silence': 0.0, 'users': {}}
        for r in rows:
            sp = float(r['sp'] or 0)
            if r['source'] == 'instructor':
                t['teacher'] += sp
            elif r['source'] == 'student':
                t['students'] += sp
                t['users'][r['user_id']] = t['users'].get(r['user_id'], 0.0) + sp
            else:
                t['room_students'] += float(r['ss'] or 0)
            t['noise'] += float(r['ns'] or 0)
            t['loud'] += float(r['ls'] or 0)
            t['silence'] += float(r['si'] or 0)
        with _tlock:
            _totals.setdefault(session_id, t)
            t = _totals[session_id]
    return t


def talk_split(t):
    student = t['students'] + t['room_students']
    speech = t['teacher'] + student
    return {'teacherSeconds': round(t['teacher'], 1), 'studentSeconds': round(student, 1),
            'teacherPct': round(100 * t['teacher'] / speech, 1) if speech else None,
            'studentPct': round(100 * student / speech, 1) if speech else None,
            'noiseSeconds': round(t['noise'], 1), 'loudSeconds': round(t['loud'], 1)}


def on_close(session_id):
    with _tlock:
        _totals.pop(session_id, None)
        _teacher_recent.pop(session_id, None)
        _last_speech.pop(session_id, None)
        for key in [k for k in _cool if k[0] == session_id]:
            _cool.pop(key, None)


@socketio.on('audio_stats')
def on_audio_stats(data):
    from . import classroom, roomcam, teamsettings
    sid = request.sid
    c = _clients.get(sid)
    if not c or not c['meeting'] or not isinstance(data, dict):
        return {'ok': False}
    session_id = c['meeting']
    st = classroom.settings_for(session_id)
    if not st.get('audio', True):
        return {'ok': False, 'off': True}
    vals = {k: _num(data.get(k), 0, 120) for k in NUM_KEYS}
    if vals['seconds'] is None or vals['seconds'] <= 0 or any(v is None for v in vals.values()):
        return {'ok': False}
    avg_db = _num(data.get('avgDb'), -120, 10)
    peak_db = _num(data.get('peakDb'), -120, 10)
    if roomcam.is_room(sid):
        source = 'room'
    elif c['role'] == 'instructor':
        source = 'instructor'
    else:
        source = 'student'
    if (source == 'instructor' and not st.get('audioTeacher', True)) or (source == 'student' and not st.get('audioStudent', True)):
        return {'ok': False, 'off': True}
    if not st.get('audioNoise', True):
        vals['noise'] = vals['loud'] = 0.0
    now = time.time()
    t = totals(session_id)            # load earlier totals before adding this report (no double counting)
    student_room = None
    with _tlock:
        if source == 'instructor':
            rec = _teacher_recent.setdefault(session_id, [])
            rec.append((now, vals['speech'], vals['seconds']))
            del rec[:-20]
        elif source == 'room':
            # speech in the room while the instructor's own microphone heard no speech = students speaking
            window = vals['seconds'] + 1.0
            teacher_sp = sum(sp for t0, sp, _w in _teacher_recent.get(session_id, []) if now - t0 <= window)
            student_room = max(0.0, vals['speech'] - teacher_sp)
        _last_speech.setdefault(session_id, now)
        if vals['speech'] > 0.3:
            _last_speech[session_id] = now
    db.execute("""INSERT INTO audio_stats (session_id, user_id, source, speech_seconds, noise_seconds, silence_seconds, loud_seconds,
                                           muted_seconds, student_speech_seconds, avg_db, peak_db, window_seconds)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (session_id, c['user_id'], source, vals['speech'], vals['noise'], vals['silence'], vals['loud'], vals['muted'],
                student_room, avg_db, peak_db, vals['seconds']))
    with _tlock:
        if source == 'instructor':
            t['teacher'] += vals['speech']
        elif source == 'student':
            t['students'] += vals['speech']
            t['users'][c['user_id']] = t['users'].get(c['user_id'], 0.0) + vals['speech']
        else:
            t['room_students'] += student_room or 0.0
        t['noise'] += vals['noise']
        t['loud'] += vals['loud']
        t['silence'] += vals['silence']
    # classroom events: excessive noise, long silence
    if vals['loud'] >= vals['seconds'] * 0.5 and _ready(session_id, 'noise', now, 60):
        teamsettings.event(session_id, c['user_id'], 'noise', f'loud sound on {source} microphone ({peak_db} dBFS peak)')
        socketio.emit('audio_event', {'type': 'noise', 'source': source, 'name': c['name']}, to=f'monitor:{session_id}')
    with _tlock:
        quiet_for = now - _last_speech.get(session_id, now)
    if quiet_for >= 60 and _ready(session_id, 'silence', now, 300):
        teamsettings.event(session_id, None, 'silence', 'no speech detected for 60 s')
        socketio.emit('audio_event', {'type': 'silence', 'seconds': int(quiet_for)}, to=f'monitor:{session_id}')
    socketio.emit('audio_live', {'userId': c['user_id'], 'name': c['name'], 'source': source,
                                 'speaking': vals['speech'] >= 0.5, 'level': avg_db, 'peak': peak_db,
                                 'speech': vals['speech'], 'noise': vals['noise'], 'seconds': vals['seconds'],
                                 'userSpeech': round(t['users'].get(c['user_id'], 0.0), 1),
                                 'split': talk_split(t)}, to=f'monitor:{session_id}')
    return {'ok': True}


def _ready(session_id, kind, now, cooldown):
    with _tlock:
        if now < _cool.get((session_id, kind), 0):
            return False
        _cool[(session_id, kind)] = now + cooldown
        return True
