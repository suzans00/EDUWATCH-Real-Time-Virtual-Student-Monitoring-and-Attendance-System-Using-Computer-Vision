"""
Student Activity Matrix, Distraction Matrix and Baseline-vs-Actual comparison.

Everything here is computed from recorded observations in the database — nothing is invented:
  Observed (measured)   minutes on camera, speaking time (audio module), chat messages, raised hands,
                        reactions, poll answers, screen shares, movement events, objects seen
  AI estimate           share of 3-s windows classified attentive / distracted / sleeping / absent,
                        average attention score, distraction events (alerts + phone/book detections)

Baseline vs actual (per team, set in the Control center):
  deviation % = (actual − baseline) / baseline × 100
  Classroom activity index = Σ wᵢ · min(ratioᵢ, 1.5) / Σ wᵢ × 100, where ratioᵢ = actual/baseline,
  except distraction where ratio = baseline/actual (fewer events is better).
  The index describes observed classroom activity only; it is not a measure of learning or ability.
"""
import csv
import io
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, render_template, request

from . import db, teamsettings
from .security import role_required, uid

bp = Blueprint('activity', __name__)

PARTICIPATION = ('chat', 'hand', 'reaction', 'poll_vote', 'screen_share')
STATE_ORDER = ('present', 'distracted', 'sleeping', 'absent')


# ============================================================================ helpers
def parse_range(args, default_days=30):
    today = date.today()
    try:
        d_to = datetime.strptime(args.get('to'), '%Y-%m-%d').date() if args.get('to') else today
    except ValueError:
        d_to = today
    try:
        d_from = datetime.strptime(args.get('from'), '%Y-%m-%d').date() if args.get('from') else d_to - timedelta(days=default_days - 1)
    except ValueError:
        d_from = d_to - timedelta(days=default_days - 1)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    return d_from, d_to


def owned_team(team_id):
    t = db.one('SELECT * FROM teams WHERE team_id = %s AND owner_id = %s', (team_id, uid()))
    if not t:
        abort(404)
    return t


def _sessions(team_id, d_from, d_to, session_id=None):
    if session_id:
        return db.query("SELECT * FROM sessions WHERE session_id = %s AND team_id = %s AND status <> 'scheduled'", (session_id, team_id))
    return db.query("""SELECT * FROM sessions WHERE team_id = %s AND status <> 'scheduled'
                       AND DATE(COALESCE(start_time, created_at)) BETWEEN %s AND %s ORDER BY start_time""", (team_id, d_from, d_to))


def _ids_clause(ids):
    return '(' + ','.join(str(int(i)) for i in ids) + ')' if ids else '(0)'


def pct(part, whole):
    return round(100.0 * float(part) / float(whole), 1) if whole else None


def heat(v):
    """CSS class for a 0–100 value (heatmap)."""
    if v is None:
        return 'heat-na'
    return f'heat-{max(0, min(10, int(round(float(v) / 10))))}'


# ============================================================================ student matrix
def student_matrix(team_id, d_from, d_to, session_id=None):
    sessions = _sessions(team_id, d_from, d_to, session_id)
    sids = _ids_clause([s['session_id'] for s in sessions])
    students = db.query("""SELECT u.user_id, u.name, st.roll_no FROM team_members tm JOIN users u ON u.user_id = tm.user_id
                           JOIN students st ON st.student_id = u.user_id
                           WHERE tm.team_id = %s AND tm.role = 'member' ORDER BY st.roll_no""", (team_id,))
    eng = {r['student_id']: r for r in db.query(f"""
        SELECT student_id, COUNT(*) AS windows, SUM(status='present') AS present, SUM(status='distracted') AS distracted,
               SUM(status='sleeping') AS sleeping, SUM(status='absent') AS absent, AVG(attention_score) AS attention,
               SUM(source='room') AS room_windows
          FROM engagement_records WHERE session_id IN {sids} GROUP BY student_id""")}
    att = {r['student_id']: r for r in db.query(f"""
        SELECT student_id, SUM(present_seconds) AS seconds, COUNT(*) AS sessions, SUM(status='present') AS present_sessions,
               AVG(attendance_percentage) AS attendance FROM attendance WHERE session_id IN {sids} GROUP BY student_id""")}
    events = {}
    for r in db.query(f"""SELECT user_id, type, COUNT(*) AS n FROM activity_events WHERE session_id IN {sids} AND user_id IS NOT NULL
                          GROUP BY user_id, type"""):
        events.setdefault(r['user_id'], {})[r['type']] = int(r['n'])
    alerts = {r['student_id']: int(r['n']) for r in db.query(f"""
        SELECT student_id, COUNT(*) AS n FROM alerts WHERE session_id IN {sids}
           AND type IN ('sleeping','distracted','phone_detected') GROUP BY student_id""")}
    speech = {r['user_id']: float(r['s'] or 0) for r in db.query(f"""
        SELECT user_id, SUM(speech_seconds) AS s FROM audio_stats WHERE session_id IN {sids} AND source = 'student' GROUP BY user_id""")}
    prev = _previous_attentive(team_id, d_from, d_to) if not session_id else {}
    rows = []
    for s in students:
        e = eng.get(s['user_id']) or {}
        a = att.get(s['user_id']) or {}
        ev = events.get(s['user_id'], {})
        w = int(e.get('windows') or 0)
        hours = float(a.get('seconds') or 0) / 3600
        participation = sum(ev.get(k, 0) for k in PARTICIPATION)
        distraction = alerts.get(s['user_id'], 0) + ev.get('object', 0)
        attentive = pct(e.get('present') or 0, w)
        row = {
            'student_id': s['user_id'], 'name': s['name'], 'roll_no': s['roll_no'],
            # observed
            'sessions': int(a.get('sessions') or 0), 'minutes': round(float(a.get('seconds') or 0) / 60, 1),
            'speaking_seconds': round(speech.get(s['user_id'], 0.0), 1),
            'chat': ev.get('chat', 0), 'hand': ev.get('hand', 0), 'reaction': ev.get('reaction', 0),
            'poll_vote': ev.get('poll_vote', 0), 'screen_share': ev.get('screen_share', 0),
            'participation': participation, 'movement': ev.get('movement', 0), 'objects': ev.get('object', 0),
            # AI estimates
            'windows': w, 'attentive_pct': attentive, 'distracted_pct': pct(e.get('distracted') or 0, w),
            'sleeping_pct': pct(e.get('sleeping') or 0, w), 'absent_pct': pct(e.get('absent') or 0, w),
            'attention': round(float(e['attention']), 1) if e.get('attention') is not None else None,
            'distraction_events': distraction,
            'attendance': round(float(a['attendance']), 1) if a.get('attendance') is not None else None,
            # rates
            'participation_hour': round(participation / hours, 2) if hours > 0.01 else None,
            'distraction_hour': round(distraction / hours, 2) if hours > 0.01 else None,
            'room_windows': int(e.get('room_windows') or 0),
        }
        p = prev.get(s['user_id'])
        row['trend'] = round(attentive - p, 1) if attentive is not None and p is not None else None
        rows.append(row)
    return {'sessions': sessions, 'rows': rows}


def _previous_attentive(team_id, d_from, d_to):
    """Each student's attentive % in the period of equal length just before [d_from, d_to]."""
    span = (d_to - d_from).days + 1
    p_to = d_from - timedelta(days=1)
    p_from = p_to - timedelta(days=span - 1)
    sids = _ids_clause([s['session_id'] for s in _sessions(team_id, p_from, p_to)])
    return {r['student_id']: pct(r['present'], r['windows']) for r in db.query(f"""
        SELECT student_id, COUNT(*) AS windows, SUM(status='present') AS present FROM engagement_records
         WHERE session_id IN {sids} GROUP BY student_id""")}


# ============================================================================ daily / weekly matrices
def period_matrix(team_id, d_from, d_to, by='day'):
    """Students × days (or ISO weeks): attentive % of analysed windows."""
    sessions = _sessions(team_id, d_from, d_to)
    sids = _ids_clause([s['session_id'] for s in sessions])
    key = "DATE_FORMAT(er.`timestamp`, '%%Y-%%m-%%d')" if by == 'day' else "DATE_FORMAT(er.`timestamp`, '%%x-W%%v')"
    data = db.query(f"""SELECT er.student_id, {key} AS period, COUNT(*) AS windows, SUM(er.status='present') AS present,
                               AVG(er.attention_score) AS attention
                          FROM engagement_records er WHERE er.session_id IN {sids}
                         GROUP BY er.student_id, period ORDER BY period""", ())   # () so %% becomes %
    periods = sorted({r['period'] for r in data})
    students = db.query("""SELECT u.user_id, u.name, st.roll_no FROM team_members tm JOIN users u ON u.user_id = tm.user_id
                           JOIN students st ON st.student_id = u.user_id WHERE tm.team_id = %s AND tm.role = 'member'
                           ORDER BY st.roll_no""", (team_id,))
    cell = {(r['student_id'], r['period']): pct(r['present'], r['windows']) for r in data}
    rows = []
    for s in students:
        vals = [cell.get((s['user_id'], p)) for p in periods]
        known = [v for v in vals if v is not None]
        rows.append({'name': s['name'], 'roll_no': s['roll_no'], 'cells': vals,
                     'average': round(sum(known) / len(known), 1) if known else None})
    totals = []
    for p in periods:
        col = [cell[(s['user_id'], p)] for s in students if (s['user_id'], p) in cell]
        totals.append(round(sum(col) / len(col), 1) if col else None)
    return {'periods': periods, 'rows': rows, 'totals': totals}


# ============================================================================ classroom matrix (one row per meeting)
def session_metrics(session_id):
    e = db.one("""SELECT COUNT(*) AS windows, SUM(status='present') AS present, SUM(status='distracted') AS distracted,
                         SUM(status='sleeping') AS sleeping, SUM(status='absent') AS absent, AVG(attention_score) AS attention,
                         COUNT(DISTINCT student_id) AS students FROM engagement_records WHERE session_id = %s""", (session_id,))
    a = db.one("""SELECT SUM(present_seconds) AS seconds, SUM(status='present') AS present, COUNT(*) AS total
                    FROM attendance WHERE session_id = %s""", (session_id,))
    au = db.one("""SELECT SUM(CASE WHEN source='instructor' THEN speech_seconds ELSE 0 END) AS teacher,
                          SUM(CASE WHEN source='student' THEN speech_seconds ELSE 0 END)
                            + SUM(CASE WHEN source='room' THEN COALESCE(student_speech_seconds,0) ELSE 0 END) AS student,
                          SUM(noise_seconds) AS noise, SUM(loud_seconds) AS loud
                     FROM audio_stats WHERE session_id = %s""", (session_id,))
    ev = {r['type']: int(r['n']) for r in db.query(
        'SELECT type, COUNT(*) AS n FROM activity_events WHERE session_id = %s GROUP BY type', (session_id,))}
    al = db.one("""SELECT COUNT(*) AS n FROM alerts WHERE session_id = %s AND type IN ('sleeping','distracted','phone_detected')""",
                (session_id,))['n']
    room = db.one('SELECT AVG(detected) AS detected, AVG(attentive) AS attentive, COUNT(*) AS windows FROM room_summaries WHERE session_id = %s',
                  (session_id,))
    hours = float(a['seconds'] or 0) / 3600
    teacher, student = float(au['teacher'] or 0), float(au['student'] or 0)
    speech = teacher + student
    participation = sum(ev.get(k, 0) for k in PARTICIPATION)
    distraction = int(al or 0) + ev.get('object', 0)
    w = int(e['windows'] or 0)
    return {
        'windows': w, 'students': int(e['students'] or 0), 'attended': int(a['present'] or 0), 'enrolled': int(a['total'] or 0),
        'attentive_pct': pct(e['present'] or 0, w), 'distracted_pct': pct(e['distracted'] or 0, w),
        'sleeping_pct': pct(e['sleeping'] or 0, w), 'absent_pct': pct(e['absent'] or 0, w),
        'attention': round(float(e['attention']), 1) if e['attention'] is not None else None,
        'teacher_talk_pct': pct(teacher, speech), 'student_talk_pct': pct(student, speech),
        'teacher_seconds': round(teacher, 1), 'student_seconds': round(student, 1),
        'noise_seconds': round(float(au['noise'] or 0), 1), 'loud_seconds': round(float(au['loud'] or 0), 1),
        'participation': participation, 'distraction': distraction, 'student_hours': round(hours, 2),
        'participation_hour': round(participation / hours, 2) if hours > 0.01 else None,
        'distraction_hour': round(distraction / hours, 2) if hours > 0.01 else None,
        'room_detected': round(float(room['detected']), 1) if room and room['detected'] is not None else None,
        'room_attentive': round(float(room['attentive']), 1) if room and room['attentive'] is not None else None,
        'events': ev,
    }


def classroom_matrix(team_id, d_from, d_to):
    rows = []
    for s in _sessions(team_id, d_from, d_to):
        m = session_metrics(s['session_id'])
        m.update(session_id=s['session_id'], title=s['title'], date=s['start_time'] or s['created_at'])
        rows.append(m)
    return rows


# ============================================================================ distraction matrix (students × time)
def distraction_matrix(session_id, max_cols=60):
    s = db.one('SELECT * FROM sessions WHERE session_id = %s', (session_id,))
    recs = db.query("""SELECT er.student_id, er.status, er.`timestamp` AS ts, u.name, st.roll_no
                         FROM engagement_records er JOIN users u ON u.user_id = er.student_id JOIN students st ON st.student_id = er.student_id
                        WHERE er.session_id = %s ORDER BY er.`timestamp`""", (session_id,))
    room = db.query("""SELECT ro.track_id, ro.student_id, ro.state, ro.created_at AS ts, u.name
                         FROM room_observations ro LEFT JOIN users u ON u.user_id = ro.student_id
                        WHERE ro.session_id = %s ORDER BY ro.created_at""", (session_id,))
    times = [r['ts'] for r in recs] + [r['ts'] for r in room]
    if not times:
        return {'columns': [], 'rows': [], 'bin_minutes': 1, 'room_rows': [], 'totals': []}
    start, end = min(times), max(times)
    minutes = max(1, int((end - start).total_seconds() // 60) + 1)
    bin_m = max(1, -(-minutes // max_cols))
    ncols = -(-minutes // bin_m)
    cols = [(start + timedelta(minutes=i * bin_m)).strftime('%H:%M') for i in range(ncols)]

    def col_of(ts):
        return min(ncols - 1, int((ts - start).total_seconds() // 60) // bin_m)

    grid = {}
    names = {}
    for r in recs:
        names[r['student_id']] = (r['name'], r['roll_no'])
        cells = grid.setdefault(r['student_id'], [dict() for _ in range(ncols)])
        c = cells[col_of(r['ts'])]
        c[r['status']] = c.get(r['status'], 0) + 1
    rows = []
    for sid, cells in grid.items():
        out = []
        for c in cells:
            if not c:
                out.append({'state': 'none', 'n': 0})
            else:
                st = max(c.items(), key=lambda kv: (kv[1], -STATE_ORDER.index(kv[0])))[0]
                out.append({'state': st, 'n': sum(c.values()), 'counts': c})
        problems = sum(1 for c in out if c['state'] in ('distracted', 'sleeping'))
        rows.append({'student_id': sid, 'name': names[sid][0], 'roll_no': names[sid][1], 'cells': out, 'problems': problems})
    rows.sort(key=lambda r: r['roll_no'] or '')
    rgrid, rnames = {}, {}
    for r in room:
        rnames[r['track_id']] = r['name'] or f"Person #{r['track_id']}"
        rgrid.setdefault(r['track_id'], [dict() for _ in range(ncols)])
        c = rgrid[r['track_id']][col_of(r['ts'])]
        c[r['state']] = c.get(r['state'], 0) + 1
    room_rows = []
    for tid, cells in rgrid.items():
        out = [{'state': (max(c.items(), key=lambda kv: kv[1])[0] if c else 'none')} for c in cells]
        room_rows.append({'track': tid, 'name': rnames[tid], 'cells': out})
    totals = []
    for i in range(ncols):
        col = [r['cells'][i]['state'] for r in rows if r['cells'][i]['state'] != 'none']
        bad = sum(1 for x in col if x in ('distracted', 'sleeping'))
        totals.append(pct(bad, len(col)))
    return {'columns': cols, 'rows': rows, 'bin_minutes': bin_m, 'room_rows': room_rows, 'totals': totals,
            'title': s['title'] if s else ''}


# ============================================================================ baseline vs actual
INDICATORS = [
    # key, label, baseline setting, weight setting, higher_is_better
    ('attentive_pct', 'Attentive windows (%)', 'base_attentive_pct', 'w_attention', True),
    ('teacher_talk_pct', 'Teacher speaking time (%)', 'base_teacher_talk_pct', None, None),
    ('student_talk_pct', 'Student speaking time (%)', 'base_student_talk_pct', 'w_speaking', True),
    ('participation_hour', 'Participation events per student-hour', 'base_participation_hour', 'w_participation', True),
    ('distraction_hour', 'Distraction events per student-hour', 'base_distraction_hour', 'w_distraction', False),
]


def _aggregate(metric_rows):
    """Combine several meetings' metrics (weighted by windows / speech / student-hours)."""
    if not metric_rows:
        return {}
    w = sum(m['windows'] for m in metric_rows)
    att = sum((m['attentive_pct'] or 0) * m['windows'] for m in metric_rows)
    teacher = sum(m['teacher_seconds'] for m in metric_rows)
    student = sum(m['student_seconds'] for m in metric_rows)
    hours = sum(m['student_hours'] for m in metric_rows)
    part = sum(m['participation'] for m in metric_rows)
    dis = sum(m['distraction'] for m in metric_rows)
    return {'attentive_pct': round(att / w, 1) if w else None,
            'teacher_talk_pct': pct(teacher, teacher + student), 'student_talk_pct': pct(student, teacher + student),
            'participation_hour': round(part / hours, 2) if hours > 0.01 else None,
            'distraction_hour': round(dis / hours, 2) if hours > 0.01 else None}


def baseline_compare(team_id, d_from=None, d_to=None, session_id=None, history_n=5):
    st = teamsettings.get(team_id)
    if session_id:
        actual = _aggregate([session_metrics(session_id)])
        s = db.one('SELECT start_time FROM sessions WHERE session_id = %s', (session_id,))
        hist_sessions = db.query("""SELECT session_id FROM sessions WHERE team_id = %s AND status = 'ended' AND session_id <> %s
                                    AND start_time < %s ORDER BY start_time DESC LIMIT %s""",
                                 (team_id, session_id, s['start_time'] or datetime.now(), history_n))
    else:
        actual = _aggregate([session_metrics(x['session_id']) for x in _sessions(team_id, d_from, d_to)])
        hist_sessions = db.query("""SELECT session_id FROM sessions WHERE team_id = %s AND status = 'ended'
                                    AND DATE(start_time) < %s ORDER BY start_time DESC LIMIT %s""", (team_id, d_from, history_n))
    history = _aggregate([session_metrics(x['session_id']) for x in hist_sessions])
    rows, num, den = [], 0.0, 0.0
    for key, label, base_key, w_key, higher in INDICATORS:
        base = float(st[base_key])
        act = actual.get(key)
        hist = history.get(key)
        dev = round((act - base) / base * 100, 1) if act is not None and base else None
        hist_dev = round((act - hist) / hist * 100, 1) if act is not None and hist else None
        weight = int(st[w_key]) if w_key else 0
        ratio = None
        if act is not None and base and weight:
            if higher:
                ratio = min(act / base, 1.5)
            else:
                ratio = min(base / act, 1.5) if act > 0 else 1.5
            num += weight * ratio
            den += weight
        rows.append({'key': key, 'label': label, 'baseline': base, 'actual': act, 'history': hist, 'deviation': dev,
                     'history_deviation': hist_dev, 'weight': weight, 'ratio': round(ratio, 3) if ratio is not None else None,
                     'higher_is_better': higher})
    index = round(num / den * 100, 1) if den else None
    return {'rows': rows, 'index': index, 'history_sessions': len(hist_sessions), 'settings': st}


# ============================================================================ pages
@bp.get('/insights/team/<int:team_id>/activity')
@role_required('instructor')
def team_activity(team_id):
    t = owned_team(team_id)
    view = request.args.get('view', 'students')
    d_from, d_to = parse_range(request.args)
    session_id = request.args.get('session', type=int)
    ctx = {'t': t, 'view': view, 'd_from': d_from, 'd_to': d_to, 'session_id': session_id, 'heat': heat,
           'all_sessions': _sessions(team_id, d_from, d_to)}
    if view == 'daily':
        ctx['pm'] = period_matrix(team_id, d_from, d_to, 'day')
    elif view == 'weekly':
        ctx['pm'] = period_matrix(team_id, d_from, d_to, 'week')
    elif view == 'classroom':
        ctx['classroom'] = classroom_matrix(team_id, d_from, d_to)
    elif view == 'baseline':
        ctx['cmp'] = baseline_compare(team_id, d_from, d_to, session_id=session_id)
    elif view == 'distraction':
        if not session_id and ctx['all_sessions']:
            session_id = ctx['all_sessions'][-1]['session_id']
            ctx['session_id'] = session_id
        ctx['dm'] = distraction_matrix(session_id) if session_id else None
    else:
        ctx['view'] = 'students'
        ctx['sm'] = student_matrix(team_id, d_from, d_to, session_id)
    return render_template('insights/activity.html', **ctx)


@bp.get('/insights/team/<int:team_id>/activity.csv')
@role_required('instructor')
def team_activity_csv(team_id):
    t = owned_team(team_id)
    d_from, d_to = parse_range(request.args)
    sm = student_matrix(team_id, d_from, d_to, request.args.get('session', type=int))
    buf = io.StringIO()
    cols = ['roll_no', 'name', 'sessions', 'minutes', 'speaking_seconds', 'chat', 'hand', 'reaction', 'poll_vote', 'screen_share',
            'participation', 'movement', 'objects', 'windows', 'attentive_pct', 'distracted_pct', 'sleeping_pct', 'absent_pct',
            'attention', 'distraction_events', 'participation_hour', 'distraction_hour', 'trend']
    w = csv.writer(buf)
    w.writerow([f'Student activity matrix — {t["name"]} — {d_from} to {d_to}'])
    w.writerow(['Observed columns: sessions…objects. AI-estimate columns: windows…distraction_events.'])
    w.writerow(cols)
    for r in sm['rows']:
        w.writerow([r[c] if r[c] is not None else '' for c in cols])
    db.execute("INSERT INTO reports (instructor_id, session_id, type, file_path) VALUES (%s, NULL, 'activity_csv', %s)",
               (uid(), f'activity-team{team_id}-{d_from}-{d_to}.csv'))
    return Response(buf.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=activity-{t["code"]}-{d_from}-{d_to}.csv'})
