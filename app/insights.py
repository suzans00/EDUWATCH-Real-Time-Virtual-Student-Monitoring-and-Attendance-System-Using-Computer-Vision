"""Insights (instructor): attendance, engagement and alert history per meeting, with CSV/PDF export."""
from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for

from . import db, reports
from .security import role_required, uid

bp = Blueprint('insights', __name__)


def _session_or_404(session_id):
    s = db.one("""SELECT s.*, t.name AS team_name, t.code, t.team_id FROM sessions s JOIN teams t ON t.team_id = s.team_id
                  WHERE s.session_id = %s AND t.owner_id = %s""", (session_id, uid()))
    if not s:
        abort(404)
    return s


@bp.get('/insights')
@role_required('instructor')
def index():
    sessions = db.query("""SELECT s.session_id, s.title, s.start_time, s.end_time, s.status, t.name AS team_name, t.code, t.color,
                                  (SELECT COUNT(*) FROM attendance a WHERE a.session_id = s.session_id AND a.status = 'present') AS present,
                                  (SELECT COUNT(*) FROM attendance a WHERE a.session_id = s.session_id) AS total,
                                  (SELECT COUNT(*) FROM alerts a WHERE a.session_id = s.session_id) AS alerts,
                                  (SELECT ROUND(AVG(er.attention_score), 1) FROM engagement_records er WHERE er.session_id = s.session_id) AS attention
                             FROM sessions s JOIN teams t ON t.team_id = s.team_id
                            WHERE t.owner_id = %s AND s.status <> 'scheduled' ORDER BY s.start_time DESC LIMIT 300""", (uid(),))
    stats = db.one("""SELECT COUNT(*) AS meetings,
                             ROUND(AVG((SELECT AVG(a.attendance_percentage) FROM attendance a WHERE a.session_id = s.session_id)), 1) AS attendance,
                             ROUND(AVG((SELECT AVG(er.attention_score) FROM engagement_records er WHERE er.session_id = s.session_id)), 1) AS attention,
                             SUM((SELECT COUNT(*) FROM alerts a WHERE a.session_id = s.session_id)) AS alerts
                        FROM sessions s JOIN teams t ON t.team_id = s.team_id WHERE t.owner_id = %s AND s.status = 'ended'""", (uid(),))
    teams = db.query('SELECT * FROM teams WHERE owner_id = %s ORDER BY name', (uid(),))
    return render_template('insights/index.html', sessions=sessions, stats=stats, teams=teams)


@bp.get('/insights/reports')
@role_required('instructor')
def reports_page():
    """PDF reports with filters: report type, class, student, date range."""
    from . import activity, pdfreports
    teams = db.query('SELECT * FROM teams WHERE owner_id = %s ORDER BY name', (uid(),))
    team_id = request.args.get('team', type=int) or (teams[0]['team_id'] if teams else None)
    d_from, d_to = activity.parse_range(request.args)
    students = db.query("""SELECT u.user_id, u.name, st.roll_no FROM team_members tm JOIN users u ON u.user_id = tm.user_id
                           JOIN students st ON st.student_id = u.user_id WHERE tm.team_id = %s AND tm.role = 'member'
                           ORDER BY st.roll_no""", (team_id,)) if team_id else []
    kind = request.args.get('kind')
    if kind:
        if kind == 'teacher':
            path = pdfreports.teacher_report(uid(), d_from, d_to)
        else:
            if not team_id or not any(t['team_id'] == team_id for t in teams):
                abort(404)
            if kind == 'classroom':
                path = pdfreports.classroom_report(team_id, d_from, d_to, uid())
            elif kind == 'student':
                sid = request.args.get('student', type=int)
                if not any(s['user_id'] == sid for s in students):
                    flash('Choose a student of this class.', 'error')
                    return redirect(url_for('.reports_page', team=team_id))
                path = pdfreports.student_report(team_id, sid, d_from, d_to, uid())
            else:
                abort(404)
        return send_file(path, as_attachment=True, download_name=path.name)
    return render_template('insights/reports.html', teams=teams, team_id=team_id, students=students, d_from=d_from, d_to=d_to)


@bp.get('/insights/<int:session_id>')
@role_required('instructor')
def session_report(session_id):
    import json
    s = _session_or_404(session_id)
    polls = []
    members = db.one("SELECT COUNT(*) AS n FROM team_members WHERE team_id = %s AND role = 'member'", (s['team_id'],))['n']
    for p in db.query('SELECT * FROM polls WHERE session_id = %s ORDER BY poll_id', (session_id,)):
        opts = json.loads(p['options'])
        counts = [0] * len(opts)
        for r in db.query('SELECT option_index, COUNT(*) AS c FROM poll_votes WHERE poll_id = %s GROUP BY option_index', (p['poll_id'],)):
            if r['option_index'] < len(opts):
                counts[r['option_index']] = int(r['c'])
        total = sum(counts)
        polls.append({'question': p['question'], 'options': opts, 'counts': counts, 'total': total, 'correct': p['correct_index'],
                      'pct': [round(c * 100 / total) if total else 0 for c in counts],
                      'participation': round(total * 100 / members) if members else 0,
                      'right_pct': round(counts[p['correct_index']] * 100 / total) if total and p['correct_index'] is not None else None})
    board = db.one('SELECT data FROM whiteboards WHERE session_id = %s', (session_id,))
    board_ops = board['data'] if board and board['data'] and board['data'] != '[]' else None
    return render_template('insights/session.html', s=s, polls=polls, board_ops=board_ops, **reports.session_data(session_id))


@bp.get('/insights/<int:session_id>/<kind>')
@role_required('instructor')
def download(session_id, kind):
    _session_or_404(session_id)
    makers = {'attendance.csv': reports.attendance_csv, 'engagement.csv': reports.engagement_csv, 'report.pdf': reports.session_pdf}
    if kind not in makers:
        abort(404)
    path = makers[kind](session_id, uid())
    return send_file(path, as_attachment=True, download_name=path.name)
