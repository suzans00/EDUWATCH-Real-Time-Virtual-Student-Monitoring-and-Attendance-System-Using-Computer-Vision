"""Calendar: weekly view of class times (schedules) and scheduled / live / past meetings."""
from datetime import date, datetime, timedelta

from flask import Blueprint, render_template, request, url_for

from . import db, services
from .security import login_required, uid

bp = Blueprint('calendar', __name__)


@bp.get('/calendar')
@login_required
def index():
    try:
        day = datetime.strptime(request.args.get('date', ''), '%Y-%m-%d').date()
    except ValueError:
        day = date.today()
    start = day - timedelta(days=(day.weekday() + 1) % 7)          # week starts on Sunday
    days = [start + timedelta(days=i) for i in range(7)]
    end = start + timedelta(days=7)
    events = []
    for s in db.query("""SELECT cs.*, t.name AS team_name, t.color, t.team_id FROM class_schedules cs
                         JOIN team_members m ON m.team_id = cs.team_id AND m.user_id = %s
                         JOIN teams t ON t.team_id = cs.team_id""", (uid(),)):
        d = days[s['day_of_week']]
        st, en = _minutes(s['start_time']), _minutes(s['end_time'])
        events.append({'day': (d - start).days, 'start': st, 'end': en, 'title': s['team_name'], 'kind': 'class',
                       'color': s['color'], 'link': url_for('teams.team', team_id=s['team_id']),
                       'time': f'{st // 60:02d}:{st % 60:02d}–{en // 60:02d}:{en % 60:02d}'})
    for s in db.query("""SELECT s.*, t.name AS team_name, t.color, m.role AS my_role FROM sessions s
                         JOIN team_members m ON m.team_id = s.team_id AND m.user_id = %s
                         JOIN teams t ON t.team_id = s.team_id
                        WHERE COALESCE(s.start_time, s.scheduled_start) >= %s AND COALESCE(s.start_time, s.scheduled_start) < %s""",
                      (uid(), start, end)):
        b = s['start_time'] or s['scheduled_start']
        e = s['end_time'] or s['scheduled_end'] or (b + timedelta(minutes=60))
        if e.date() != b.date():
            e = datetime.combine(b.date(), datetime.max.time()).replace(microsecond=0)
        st, en = b.hour * 60 + b.minute, max(b.hour * 60 + b.minute + 20, e.hour * 60 + e.minute)
        events.append({'day': (b.date() - start).days, 'start': st, 'end': min(en, 24 * 60), 'title': s['title'],
                       'team': s['team_name'], 'kind': s['status'], 'color': s['color'],
                       'link': url_for('meetings.meet', session_id=s['session_id']) if s['status'] != 'ended'
                       else url_for('insights.session_report', session_id=s['session_id']) if s['my_role'] == 'owner'
                       else url_for('teams.team', team_id=s['team_id']),
                       'time': f'{b:%H:%M}–{e:%H:%M}'})
    owned = [t for t in services.my_teams(uid()) if t['my_role'] == 'owner']
    return render_template('calendar/index.html', days=days, events=events, today=date.today(), owned=owned,
                           prev=(start - timedelta(days=7)).isoformat(), next=(start + timedelta(days=7)).isoformat())


def _minutes(t):
    """TIME columns come back as timedelta from PyMySQL."""
    if isinstance(t, timedelta):
        return int(t.total_seconds() // 60)
    return t.hour * 60 + t.minute
