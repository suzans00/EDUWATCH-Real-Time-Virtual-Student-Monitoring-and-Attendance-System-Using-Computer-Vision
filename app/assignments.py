"""Assignments tab: instructors create and grade; students hand in text and/or a file."""
from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from . import db, notify, services
from .security import login_required, uid
from .teams import owner_or_403, save_upload, team_or_404

bp = Blueprint('assignments', __name__)


def _parse_due(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M')
    except ValueError:
        return False


@bp.get('/assignments')
@login_required
def index():
    if session['role'] == 'instructor':
        rows = db.query("""SELECT a.*, t.name AS team_name, t.color,
                                  (SELECT COUNT(*) FROM submissions s WHERE s.assignment_id = a.assignment_id) AS handed_in,
                                  (SELECT COUNT(*) FROM submissions s WHERE s.assignment_id = a.assignment_id AND s.grade IS NULL) AS to_grade,
                                  (SELECT COUNT(*) FROM team_members m WHERE m.team_id = a.team_id AND m.role = 'member') AS students
                             FROM assignments a JOIN teams t ON t.team_id = a.team_id
                            WHERE t.owner_id = %s ORDER BY a.due_at IS NULL, a.due_at DESC, a.assignment_id DESC""", (uid(),))
    else:
        rows = db.query("""SELECT a.*, t.name AS team_name, t.color, s.submitted_at, s.grade
                             FROM assignments a JOIN teams t ON t.team_id = a.team_id
                             JOIN team_members m ON m.team_id = a.team_id AND m.user_id = %s
                             LEFT JOIN submissions s ON s.assignment_id = a.assignment_id AND s.student_id = %s
                            ORDER BY s.submitted_at IS NOT NULL, a.due_at IS NULL, a.due_at, a.assignment_id DESC""", (uid(), uid()))
    teams = [t for t in services.my_teams(uid()) if t['my_role'] == 'owner']
    return render_template('assignments/index.html', rows=rows, teams=teams, now=datetime.now())


@bp.post('/assignments')
@login_required
def create():
    try:
        team_id = int(request.form.get('team_id', 0))
    except ValueError:
        abort(400)
    t = owner_or_403(team_id)
    title = ' '.join(request.form.get('title', '').split())[:200]
    due = _parse_due(request.form.get('due_at'))
    points = request.form.get('points', '').strip()
    if len(title) < 2 or due is False or (points and not points.isdigit()):
        flash('Enter a title, a valid due date and whole-number points.', 'error')
        return redirect(url_for('.index'))
    try:
        fid = save_upload(request.files.get('file'), team_id)
    except ValueError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('.index'))
    aid = db.execute('INSERT INTO assignments (team_id, creator_id, title, instructions, due_at, points, file_id) VALUES (%s,%s,%s,%s,%s,%s,%s)',
                     (team_id, uid(), title, request.form.get('instructions', '').strip()[:10000] or None, due,
                      int(points) if points else None, fid))
    ch = services.general_channel(team_id)
    db.execute("INSERT INTO posts (channel_id, author_id, kind, ref_id, body) VALUES (%s,%s,'assignment',%s,%s)",
               (ch['channel_id'], uid(), aid, title))
    notify.notify(services.team_student_ids(team_id), 'assignment', f"New assignment in {t['name']}: {title}",
                  f"Due {due:%d %b %Y %H:%M}" if due else None, url_for('.view', assignment_id=aid), uid())
    flash('Assignment posted to the classroom.', 'success')
    return redirect(url_for('.view', assignment_id=aid))


def _assignment(assignment_id):
    a = db.one("""SELECT a.*, t.name AS team_name, t.owner_id, f.original_name AS file_name
                    FROM assignments a JOIN teams t ON t.team_id = a.team_id LEFT JOIN files f ON f.file_id = a.file_id
                   WHERE a.assignment_id = %s""", (assignment_id,))
    if not a:
        abort(404)
    a['my_role'] = team_or_404(a['team_id'])['my_role']
    return a


@bp.get('/assignments/<int:assignment_id>')
@login_required
def view(assignment_id):
    a = _assignment(assignment_id)
    mine, subs = None, []
    if a['my_role'] == 'owner':
        subs = db.query("""SELECT u.user_id, u.name, u.avatar_color, st.roll_no, s.submission_id, s.body, s.submitted_at, s.grade,
                                  s.feedback, f.file_id, f.original_name
                             FROM team_members m JOIN users u ON u.user_id = m.user_id JOIN students st ON st.student_id = u.user_id
                             LEFT JOIN submissions s ON s.assignment_id = %s AND s.student_id = u.user_id
                             LEFT JOIN files f ON f.file_id = s.file_id
                            WHERE m.team_id = %s AND m.role = 'member' ORDER BY s.submitted_at IS NULL, st.roll_no""",
                         (assignment_id, a['team_id']))
    else:
        mine = db.one("""SELECT s.*, f.original_name FROM submissions s LEFT JOIN files f ON f.file_id = s.file_id
                         WHERE s.assignment_id = %s AND s.student_id = %s""", (assignment_id, uid()))
    return render_template('assignments/view.html', a=a, mine=mine, subs=subs, now=datetime.now())


@bp.post('/assignments/<int:assignment_id>/submit')
@login_required
def submit(assignment_id):
    a = _assignment(assignment_id)
    if a['my_role'] != 'member' or session['role'] != 'student':
        abort(403)
    body = request.form.get('body', '').strip()[:10000]
    try:
        fid = save_upload(request.files.get('file'), a['team_id'])
    except ValueError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('.view', assignment_id=assignment_id))
    if not body and not fid:
        flash('Write an answer or attach a file.', 'error')
        return redirect(url_for('.view', assignment_id=assignment_id))
    db.execute("""INSERT INTO submissions (assignment_id, student_id, body, file_id) VALUES (%s,%s,%s,%s)
                  ON DUPLICATE KEY UPDATE body = VALUES(body), file_id = COALESCE(VALUES(file_id), file_id),
                                          submitted_at = NOW(), grade = NULL, graded_at = NULL""",
               (assignment_id, uid(), body or None, fid))
    notify.notify([a['owner_id']], 'submission', f"{session['name']} handed in {a['title']}", None,
                  url_for('.view', assignment_id=assignment_id), uid())
    flash('Handed in.', 'success')
    return redirect(url_for('.view', assignment_id=assignment_id))


@bp.post('/assignments/<int:assignment_id>/grade/<int:student_id>')
@login_required
def grade(assignment_id, student_id):
    a = _assignment(assignment_id)
    if a['my_role'] != 'owner':
        abort(403)
    raw = request.form.get('grade', '').strip()
    try:
        g = float(raw)
        if g < 0 or (a['points'] and g > a['points']):
            raise ValueError
    except ValueError:
        flash(f"Enter a grade between 0 and {a['points'] or 'the maximum'}.", 'error')
        return redirect(url_for('.view', assignment_id=assignment_id))
    n = db.run('UPDATE submissions SET grade = %s, feedback = %s, graded_at = NOW() WHERE assignment_id = %s AND student_id = %s',
               (g, request.form.get('feedback', '').strip()[:1000] or None, assignment_id, student_id))
    if n:
        notify.notify([student_id], 'grade', f"{a['title']} was graded: {g:g}" + (f"/{a['points']}" if a['points'] else ''),
                      None, url_for('.view', assignment_id=assignment_id), uid())
        flash('Grade saved and the student was notified.', 'success')
    return redirect(url_for('.view', assignment_id=assignment_id))


@bp.post('/assignments/<int:assignment_id>/delete')
@login_required
def delete(assignment_id):
    a = _assignment(assignment_id)
    if a['my_role'] != 'owner':
        abort(403)
    db.execute("DELETE FROM posts WHERE kind = 'assignment' AND ref_id = %s", (assignment_id,))
    db.execute('DELETE FROM assignments WHERE assignment_id = %s', (assignment_id,))
    flash('Assignment deleted.', 'success')
    return redirect(url_for('.index'))
