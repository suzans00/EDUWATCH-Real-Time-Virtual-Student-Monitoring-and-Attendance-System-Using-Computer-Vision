"""
Per-team control settings (Control center), the audit log and activity events.

Every instructor controls the teams they own: monitoring, AI detection, camera/microphone
permissions, audio analysis, recording retention and the baseline used for comparisons.
Every change is written to audit_log (who, what, when, from which address).
"""
import json
from datetime import datetime

from flask import has_request_context, request

from . import db

DEFAULTS = {
    'monitoring_enabled': 1, 'monitor_only_scheduled': 0, 'yolo_enabled': 1, 'yolo_confidence': 0.45, 'phone_confidence': 0.35,
    'allow_student_cam': 1, 'allow_student_mic': 1, 'audio_analysis': 1, 'audio_sensitivity': 5,
    'analyze_teacher_audio': 1, 'analyze_student_audio': 1, 'detect_noise': 1, 'recording_retention_days': 30,
    'base_attentive_pct': 80.0, 'base_teacher_talk_pct': 60.0, 'base_student_talk_pct': 20.0,
    'base_participation_hour': 4.0, 'base_distraction_hour': 6.0,
    'w_attention': 40, 'w_participation': 25, 'w_speaking': 15, 'w_distraction': 20,
}
BOOLS = ('monitoring_enabled', 'monitor_only_scheduled', 'yolo_enabled', 'allow_student_cam', 'allow_student_mic',
         'audio_analysis', 'analyze_teacher_audio', 'analyze_student_audio', 'detect_noise')
# name → (min, max, type)
RANGES = {
    'yolo_confidence': (0.10, 0.95, float), 'phone_confidence': (0.10, 0.95, float), 'audio_sensitivity': (1, 10, int), 'recording_retention_days': (1, 3650, int),
    'base_attentive_pct': (0, 100, float), 'base_teacher_talk_pct': (0, 100, float), 'base_student_talk_pct': (0, 100, float),
    'base_participation_hour': (0, 600, float), 'base_distraction_hour': (0.1, 600, float),
    'w_attention': (0, 100, int), 'w_participation': (0, 100, int), 'w_speaking': (0, 100, int), 'w_distraction': (0, 100, int),
}


def get(team_id):
    row = db.one('SELECT * FROM team_settings WHERE team_id = %s', (team_id,))
    out = dict(DEFAULTS)
    if row:
        for k in DEFAULTS:
            if row.get(k) is not None:
                out[k] = float(row[k]) if isinstance(DEFAULTS[k], float) else int(row[k])
    return out


def clean(values):
    """Validate a form/JSON dict; returns (clean dict, list of error messages)."""
    out, errors = {}, []
    for k in BOOLS:
        if k in values:
            v = values[k]
            out[k] = 1 if v in (True, 1, '1', 'on', 'true', 'yes') else 0
    for k, (lo, hi, typ) in RANGES.items():
        if k in values and values[k] not in (None, ''):
            try:
                v = typ(float(values[k]))
            except (TypeError, ValueError):
                errors.append(f'{k.replace("_", " ")} must be a number')
                continue
            if not lo <= v <= hi:
                errors.append(f'{k.replace("_", " ")} must be between {lo} and {hi}')
                continue
            out[k] = v
    return out, errors


def update(team_id, values, user_id):
    data, errors = clean(values)
    if errors or not data:
        return errors or ['Nothing to change.']
    before = get(team_id)
    cols = ', '.join(data)
    marks = ', '.join(['%s'] * len(data))
    updates = ', '.join(f'{k} = VALUES({k})' for k in data)
    db.execute(f'INSERT INTO team_settings (team_id, {cols}) VALUES (%s, {marks}) '
               f'ON DUPLICATE KEY UPDATE {updates}, updated_at = NOW()', (team_id, *data.values()))
    changed = {k: [before.get(k), v] for k, v in data.items() if before.get(k) != v}
    if changed:
        audit(user_id, 'team_settings_changed', 'team', team_id, changed)
    return []


def in_schedule(team_id, when=None):
    """True when `when` falls inside one of the team's weekly class times (or the team has none)."""
    when = when or datetime.now()
    rows = db.query('SELECT day_of_week, start_time, end_time FROM class_schedules WHERE team_id = %s', (team_id,))
    if not rows:
        return True
    dow = (when.weekday() + 1) % 7                      # Python Monday=0 → table Sunday=0
    now_s = when.hour * 3600 + when.minute * 60 + when.second
    for r in rows:
        if int(r['day_of_week']) != dow:
            continue
        st, en = r['start_time'], r['end_time']
        st_s = st.seconds if hasattr(st, 'seconds') else st.hour * 3600 + st.minute * 60
        en_s = en.seconds if hasattr(en, 'seconds') else en.hour * 3600 + en.minute * 60
        if st_s <= now_s <= en_s:
            return True
    return False


# --------------------------------------------------------------------------- audit log
def audit(user_id, action, target_type=None, target_id=None, detail=None):
    ip = request.remote_addr if has_request_context() else None
    if detail is not None and not isinstance(detail, str):
        detail = json.dumps(detail, default=str)
    db.execute('INSERT INTO audit_log (user_id, action, target_type, target_id, detail, ip_address) VALUES (%s,%s,%s,%s,%s,%s)',
               (user_id, action[:60], target_type, target_id, detail, ip))


def audit_for(user_id, limit=200):
    return db.query('SELECT * FROM audit_log WHERE user_id = %s ORDER BY audit_id DESC LIMIT %s', (user_id, limit))


# --------------------------------------------------------------------------- activity events
def event(session_id, user_id, kind, detail=None, confidence=None):
    db.execute('INSERT INTO activity_events (session_id, user_id, type, detail, confidence) VALUES (%s,%s,%s,%s,%s)',
               (session_id, user_id, kind[:30], (detail or '')[:255] or None, confidence))
