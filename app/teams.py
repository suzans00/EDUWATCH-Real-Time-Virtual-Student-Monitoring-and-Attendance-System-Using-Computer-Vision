"""
Teams (= classrooms): create / join with code, channels, posts + replies, files,
members (enrol by roll number), weekly schedule, settings.
"""
import mimetypes
import re
import secrets
from pathlib import Path

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
from werkzeug.utils import secure_filename

from . import db, notify, services, teamsettings
from .security import login_required, role_required, uid

bp = Blueprint('teams', __name__)
DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
TIME_RE = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
CODE_RE = re.compile(r'^EW-[A-Z0-9]{5}$')


def team_or_404(team_id):
    t = db.one('SELECT * FROM teams WHERE team_id = %s', (team_id,))
    role = services.membership(team_id, uid()) if t else None
    if not role:
        abort(404)
    t['my_role'] = role
    return t


def owner_or_403(team_id):
    t = team_or_404(team_id)
    if t['my_role'] != 'owner':
        abort(403)
    return t


# ----------------------------------------------------------------------
# Team list / create / join
# ----------------------------------------------------------------------
@bp.get('/teams')
@login_required
def index():
    return render_template('teams/index.html', teams=services.my_teams(uid()))


@bp.post('/teams')
@role_required('instructor')
def create():
    name = ' '.join(request.form.get('name', '').split())
    if not 2 <= len(name) <= 150:
        flash('Enter a classroom (subject) name of 2–150 characters.', 'error')
        return redirect(url_for('.index'))
    tid = services.create_team(uid(), name, request.form.get('description', '').strip()[:500] or None)
    db.log('team_create', f'Team {name} created', user_id=uid())
    flash('Classroom created. Share the room ID with your students, or enrol them by roll number.', 'success')
    return redirect(url_for('.team', team_id=tid, tab='members'))


@bp.post('/teams/join')
@login_required
def join():
    code = request.form.get('code', '').strip().upper()
    if code and not code.startswith('EW-'):
        code = 'EW-' + code
    return redirect(url_for('.join_code', code=code))


@bp.get('/teams/join/<code>')
@login_required
def join_code(code):
    code = code.strip().upper()
    t = db.one('SELECT * FROM teams WHERE code = %s', (code,)) if CODE_RE.match(code) else None
    if not t:
        flash('No classroom has that room ID. Room IDs look like EW-7K2QF.', 'error')
        return redirect(url_for('.index'))
    role = services.membership(t['team_id'], uid())
    if not role:
        if session['role'] != 'student':
            flash('Only students can join a classroom with its room ID.', 'error')
            return redirect(url_for('.index'))
        db.execute("INSERT IGNORE INTO team_members (team_id, user_id, role) VALUES (%s,%s,'member')", (t['team_id'], uid()))
        notify.notify([t['owner_id']], 'team', f"{session['name']} joined {t['name']}", link=url_for('.team', team_id=t['team_id'], tab='members'),
                      actor_id=uid())
        flash(f"You joined {t['name']}.", 'success')
    live = services.live_session(t['team_id'])
    if live:
        return redirect(url_for('meetings.meet', session_id=live['session_id']))
    return redirect(url_for('.team', team_id=t['team_id']))


# ----------------------------------------------------------------------
# Team page (Posts / Files / Assignments / Members / Schedule / Settings)
# ----------------------------------------------------------------------
@bp.get('/teams/<int:team_id>')
@login_required
def team(team_id):
    t = team_or_404(team_id)
    channels = db.query('SELECT * FROM channels WHERE team_id = %s ORDER BY is_general DESC, name', (team_id,))
    try:
        cid = int(request.args.get('channel') or 0)
    except ValueError:
        cid = 0
    channel = next((c for c in channels if c['channel_id'] == cid), channels[0])
    tab = request.args.get('tab', 'posts')
    if tab not in ('posts', 'files', 'members', 'schedule', 'attendance', 'settings'):
        tab = 'posts'
    ctx = {'t': t, 'channels': channels, 'channel': channel, 'tab': tab, 'days': DAYS,
           'live': services.live_session(team_id)}
    if tab == 'posts':
        ctx['posts'] = channel_posts(channel['channel_id'])
    elif tab == 'files':
        ctx['files'] = db.query("""SELECT f.*, u.name AS uploader FROM files f JOIN users u ON u.user_id = f.uploader_id
                                   WHERE f.team_id = %s ORDER BY f.file_id DESC""", (team_id,))
    elif tab == 'members':
        ctx['members'] = db.query("""SELECT u.user_id, u.name, u.email, u.avatar_color, m.role, m.joined_at, s.roll_no,
                                            s.face_registered, s.ear_baseline IS NOT NULL AS calibrated,
                                            (SELECT ROUND(AVG(a.attendance_percentage), 1) FROM attendance a
                                               JOIN sessions x ON x.session_id = a.session_id
                                              WHERE a.student_id = u.user_id AND x.team_id = %s AND x.status = 'ended') AS avg_attendance
                                       FROM team_members m JOIN users u ON u.user_id = m.user_id
                                       LEFT JOIN students s ON s.student_id = u.user_id
                                      WHERE m.team_id = %s ORDER BY m.role = 'owner' DESC, s.roll_no, u.name""", (team_id, team_id))
    elif tab == 'schedule':
        ctx['schedules'] = db.query('SELECT * FROM class_schedules WHERE team_id = %s ORDER BY day_of_week, start_time', (team_id,))
        ctx['meetings'] = db.query("""SELECT s.*, (SELECT COUNT(*) FROM attendance a WHERE a.session_id = s.session_id AND a.status = 'present') AS present
                                      FROM sessions s WHERE s.team_id = %s ORDER BY COALESCE(s.start_time, s.scheduled_start) DESC LIMIT 30""", (team_id,))
    elif tab == 'attendance':
        ctx['register'] = attendance_register(team_id, None if t['my_role'] == 'owner' else uid())
    elif tab == 'settings' and t['my_role'] != 'owner':
        abort(403)
    return render_template('teams/team.html', **ctx)


def channel_posts(channel_id, limit=60):
    top = db.query("""SELECT p.*, u.name AS author, u.avatar_color, u.role AS author_role
                        FROM posts p JOIN users u ON u.user_id = p.author_id
                       WHERE p.channel_id = %s AND p.parent_id IS NULL ORDER BY p.post_id DESC LIMIT %s""", (channel_id, limit))
    if not top:
        return []
    ph, ids = db.in_list([p['post_id'] for p in top])
    replies = db.query(f"""SELECT p.*, u.name AS author, u.avatar_color, u.role AS author_role
                             FROM posts p JOIN users u ON u.user_id = p.author_id
                            WHERE p.parent_id IN ({ph}) ORDER BY p.post_id""", ids)
    by_parent = {}
    for r in replies:
        by_parent.setdefault(r['parent_id'], []).append(r)
    cards = {}
    for kind, table, key in (('meeting', 'sessions', 'session_id'), ('assignment', 'assignments', 'assignment_id'), ('file', 'files', 'file_id')):
        refs = [p['ref_id'] for p in top if p['kind'] == kind and p['ref_id']]
        if refs:
            ph2, ids2 = db.in_list(refs)
            for row in db.query(f'SELECT * FROM {table} WHERE {key} IN ({ph2})', ids2):
                cards[(kind, row[key])] = row
    for p in top:
        p['replies'] = by_parent.get(p['post_id'], [])
        p['card'] = cards.get((p['kind'], p['ref_id']))
    return list(reversed(top))           # oldest first, newest at the bottom (like Teams)


@bp.post('/teams/<int:team_id>/channels')
@login_required
def add_channel(team_id):
    owner_or_403(team_id)
    name = ' '.join(request.form.get('name', '').split())[:80]
    if len(name) < 2:
        flash('Channel name must be at least 2 characters.', 'error')
        return redirect(url_for('.team', team_id=team_id))
    try:
        cid = db.execute('INSERT INTO channels (team_id, name, description) VALUES (%s,%s,%s)',
                         (team_id, name, request.form.get('description', '').strip()[:300] or None))
    except Exception:  # noqa: BLE001 — duplicate name
        flash('A channel with that name already exists.', 'error')
        return redirect(url_for('.team', team_id=team_id))
    return redirect(url_for('.team', team_id=team_id, channel=cid))


@bp.post('/channels/<int:channel_id>/delete')
@login_required
def delete_channel(channel_id):
    ch = db.one('SELECT * FROM channels WHERE channel_id = %s', (channel_id,))
    if not ch:
        abort(404)
    owner_or_403(ch['team_id'])
    if ch['is_general']:
        flash('The General channel cannot be deleted.', 'error')
    else:
        db.execute('DELETE FROM channels WHERE channel_id = %s', (channel_id,))
        flash('Channel deleted.', 'success')
    return redirect(url_for('.team', team_id=ch['team_id']))


# ----------------------------------------------------------------------
# Posts
# ----------------------------------------------------------------------
@bp.post('/channels/<int:channel_id>/posts')
@login_required
def add_post(channel_id):
    ch = db.one('SELECT * FROM channels WHERE channel_id = %s', (channel_id,))
    if not ch:
        abort(404)
    t = team_or_404(ch['team_id'])
    data = request.get_json(silent=True) or request.form
    body = (data.get('body') or '').strip()
    parent = data.get('parent_id')
    upload = request.files.get('file')
    parent_row = None
    if parent:
        parent_row = db.one('SELECT * FROM posts WHERE post_id = %s AND channel_id = %s AND parent_id IS NULL', (parent, channel_id))
        if not parent_row:
            abort(404)
    fid = None
    if upload and upload.filename and not parent_row:
        try:
            fid = save_upload(upload, t['team_id'], channel_id)
        except ValueError as exc:
            return jsonify(ok=False, error=str(exc)), 413
    if (not body and not fid) or len(body) > 8000:
        if request.is_json or request.headers.get('X-CSRF-Token'):
            return jsonify(ok=False, error='Write a message (up to 8000 characters) or attach a file.'), 400
        flash('Write a message first.', 'error')
        return redirect(url_for('.team', team_id=t['team_id'], channel=channel_id))
    if fid:
        pid = db.execute("INSERT INTO posts (channel_id, author_id, kind, ref_id, body) VALUES (%s,%s,'file',%s,%s)",
                         (channel_id, uid(), fid, body or db.one('SELECT original_name FROM files WHERE file_id = %s', (fid,))['original_name']))
    else:
        pid = db.execute('INSERT INTO posts (channel_id, author_id, parent_id, body) VALUES (%s,%s,%s,%s)',
                         (channel_id, uid(), parent_row['post_id'] if parent_row else None, body))
    link = url_for('.team', team_id=t['team_id'], channel=channel_id) + f'#post-{parent_row["post_id"] if parent_row else pid}'
    if parent_row:
        thread = {r['author_id'] for r in db.query('SELECT author_id FROM posts WHERE post_id = %s OR parent_id = %s',
                                                    (parent_row['post_id'], parent_row['post_id']))}
        notify.notify(thread, 'reply', f"{session['name']} replied in {t['name']} › {ch['name']}", body[:140], link, uid())
    else:
        notify.notify(services.team_member_ids(t['team_id']), 'post', f"{session['name']} posted in {t['name']} › {ch['name']}",
                      body[:140], link, uid())
    from .realtime import emit_post
    emit_post(t['team_id'], {'channelId': channel_id, 'postId': pid, 'parentId': parent_row['post_id'] if parent_row else None})
    if request.is_json or request.headers.get('X-CSRF-Token'):
        return jsonify(ok=True, id=pid)
    return redirect(link)


@bp.post('/posts/<int:post_id>/delete')
@login_required
def delete_post(post_id):
    p = db.one('SELECT p.*, c.team_id FROM posts p JOIN channels c ON c.channel_id = p.channel_id WHERE p.post_id = %s', (post_id,))
    if not p:
        abort(404)
    t = team_or_404(p['team_id'])
    if p['author_id'] != uid() and t['my_role'] != 'owner':
        abort(403)
    db.execute('DELETE FROM posts WHERE post_id = %s', (post_id,))
    return redirect(url_for('.team', team_id=p['team_id'], channel=p['channel_id']))


@bp.get('/channels/<int:channel_id>/feed')
@login_required
def feed(channel_id):
    """HTML fragment of the conversation list, used to refresh live."""
    ch = db.one('SELECT * FROM channels WHERE channel_id = %s', (channel_id,))
    if not ch:
        abort(404)
    t = team_or_404(ch['team_id'])
    return render_template('teams/_posts.html', posts=channel_posts(channel_id), t=t, channel=ch)


# ----------------------------------------------------------------------
# Files
# ----------------------------------------------------------------------
def save_upload(storage, team_id, channel_id=None):
    """Store an uploaded file under uploads/ and return its file_id (or None)."""
    if not storage or not storage.filename:
        return None
    original = storage.filename.replace('\\', '/').rsplit('/', 1)[-1][:255]
    ext = Path(secure_filename(original)).suffix.lower()[:12]
    stored = secrets.token_hex(16) + ext
    folder = Path(current_app.config['UPLOAD_DIR'])
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / stored
    storage.save(str(path))
    size = path.stat().st_size
    if size > current_app.config['MAX_UPLOAD_MB'] * 1024 * 1024:
        path.unlink()
        raise ValueError(f"Files can be at most {current_app.config['MAX_UPLOAD_MB']} MB.")
    mime = mimetypes.guess_type(original)[0] or 'application/octet-stream'
    return db.execute('INSERT INTO files (team_id, channel_id, uploader_id, original_name, stored_name, mime, size_bytes) VALUES (%s,%s,%s,%s,%s,%s,%s)',
                      (team_id, channel_id, uid(), original or 'file', stored, mime[:120], size))


@bp.post('/teams/<int:team_id>/files')
@login_required
def upload(team_id):
    t = team_or_404(team_id)
    ch = services.general_channel(team_id)
    try:
        fid = save_upload(request.files.get('file'), team_id, ch['channel_id'])
    except ValueError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('.team', team_id=team_id, tab='files'))
    if not fid:
        flash('Choose a file to upload.', 'error')
        return redirect(url_for('.team', team_id=team_id, tab='files'))
    f = db.one('SELECT * FROM files WHERE file_id = %s', (fid,))
    db.execute("INSERT INTO posts (channel_id, author_id, kind, ref_id, body) VALUES (%s,%s,'file',%s,%s)",
               (ch['channel_id'], uid(), fid, f['original_name']))
    notify.notify(services.team_member_ids(team_id), 'file', f"{session['name']} shared a file in {t['name']}", f['original_name'],
                  url_for('.team', team_id=team_id, tab='files'), uid())
    flash('File uploaded.', 'success')
    return redirect(url_for('.team', team_id=team_id, tab='files'))


IMAGE_TYPES = {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}


def file_info(file_id):
    """Small dict describing a shared file for chats and posts."""
    if not file_id:
        return None
    f = db.one('SELECT file_id, original_name, mime, size_bytes FROM files WHERE file_id = %s', (file_id,))
    if not f:
        return None
    image = f['mime'] in IMAGE_TYPES
    return {'id': f['file_id'], 'name': f['original_name'], 'size': f['size_bytes'], 'mime': f['mime'], 'image': image,
            'url': url_for('teams.download', file_id=f['file_id']),
            'preview': url_for('teams.download', file_id=f['file_id'], inline=1) if image else None}


def can_open_file(f, user_id):
    if f['team_id']:
        return bool(services.membership(f['team_id'], user_id))
    if f['uploader_id'] == user_id:
        return True
    # a file shared in a private chat: both people in that conversation may open it
    return bool(db.one("""SELECT 1 FROM messages m JOIN conversations c ON c.conversation_id = m.conversation_id
                          WHERE m.file_id = %s AND (c.user_low = %s OR c.user_high = %s) LIMIT 1""", (f['file_id'], user_id, user_id)))


@bp.get('/files/<int:file_id>')
@login_required
def download(file_id):
    f = db.one('SELECT * FROM files WHERE file_id = %s', (file_id,))
    if not f or not can_open_file(f, uid()):
        abort(404)
    path = Path(current_app.config['UPLOAD_DIR']) / f['stored_name']
    if not path.exists():
        abort(404)
    if request.args.get('inline') and f['mime'] in IMAGE_TYPES:
        return send_file(path, mimetype=f['mime'], max_age=3600)          # image preview in chats and posts
    return send_file(path, as_attachment=True, download_name=f['original_name'], mimetype=f['mime'])


@bp.post('/files/<int:file_id>/delete')
@login_required
def delete_file(file_id):
    f = db.one('SELECT * FROM files WHERE file_id = %s', (file_id,))
    if not f or not f['team_id']:
        abort(404)
    t = team_or_404(f['team_id'])
    if f['uploader_id'] != uid() and t['my_role'] != 'owner':
        abort(403)
    db.execute("DELETE FROM posts WHERE kind = 'file' AND ref_id = %s", (file_id,))
    db.execute('DELETE FROM files WHERE file_id = %s', (file_id,))
    (Path(current_app.config['UPLOAD_DIR']) / f['stored_name']).unlink(missing_ok=True)
    flash('File deleted.', 'success')
    return redirect(url_for('.team', team_id=f['team_id'], tab='files'))


# ----------------------------------------------------------------------
# Members, schedule, settings
# ----------------------------------------------------------------------
@bp.post('/teams/<int:team_id>/members')
@login_required
def enroll(team_id):
    t = owner_or_403(team_id)
    rolls = sorted({r.strip().upper() for r in re.split(r'[\s,;]+', request.form.get('roll_numbers', '')) if r.strip()})[:300]
    if not rolls:
        flash('Enter one or more roll numbers.', 'error')
        return redirect(url_for('.team', team_id=team_id, tab='members'))
    ph, vals = db.in_list(rolls)
    found = db.query(f'SELECT student_id, roll_no FROM students WHERE roll_no IN ({ph})', vals)
    added = []
    for s in found:
        if db.run("INSERT IGNORE INTO team_members (team_id, user_id, role) VALUES (%s,%s,'member')", (team_id, s['student_id'])):
            added.append(s['student_id'])
    notify.notify(added, 'team', f"You were added to {t['name']}", f"Room ID {t['code']}", url_for('.team', team_id=team_id), uid())
    missing = sorted(set(rolls) - {s['roll_no'] for s in found})
    if added:
        teamsettings.audit(uid(), 'students_added', 'team', team_id, {'students': added})
    if found:
        flash(f'{len(found)} student(s) added.', 'success')
    if missing:
        flash('Not registered yet: ' + ', '.join(missing) + '. They can sign up and then join with the room ID.', 'error')
    return redirect(url_for('.team', team_id=team_id, tab='members'))


@bp.post('/teams/<int:team_id>/members/<int:user_id>/remove')
@login_required
def remove_member(team_id, user_id):
    t = team_or_404(team_id)
    if user_id == uid() and t['my_role'] == 'member':
        db.execute('DELETE FROM team_members WHERE team_id = %s AND user_id = %s', (team_id, user_id))
        flash(f"You left {t['name']}.", 'success')
        return redirect(url_for('.index'))
    if t['my_role'] != 'owner' or user_id == t['owner_id']:
        abort(403)
    db.execute("DELETE FROM team_members WHERE team_id = %s AND user_id = %s AND role = 'member'", (team_id, user_id))
    teamsettings.audit(uid(), 'student_removed', 'team', team_id, {'student': user_id})
    flash('Student removed.', 'success')
    return redirect(url_for('.team', team_id=team_id, tab='members'))


@bp.post('/teams/<int:team_id>/schedules')
@login_required
def add_schedule(team_id):
    owner_or_403(team_id)
    try:
        day = int(request.form.get('day_of_week', -1))
    except ValueError:
        day = -1
    start, end = request.form.get('start_time', ''), request.form.get('end_time', '')
    if not (0 <= day <= 6 and TIME_RE.match(start) and TIME_RE.match(end) and start < end):
        flash('Choose a day and a start time before the end time.', 'error')
    else:
        db.execute('INSERT INTO class_schedules (team_id, day_of_week, start_time, end_time) VALUES (%s,%s,%s,%s)', (team_id, day, start, end))
        teamsettings.audit(uid(), 'schedule_added', 'team', team_id, {'day': day, 'start': start, 'end': end})
        flash('Weekly class time added. It now shows in everyone\'s calendar.', 'success')
    return redirect(url_for('.team', team_id=team_id, tab='schedule'))


@bp.post('/teams/<int:team_id>/schedules/<int:schedule_id>/delete')
@login_required
def delete_schedule(team_id, schedule_id):
    owner_or_403(team_id)
    db.execute('DELETE FROM class_schedules WHERE schedule_id = %s AND team_id = %s', (schedule_id, team_id))
    teamsettings.audit(uid(), 'schedule_deleted', 'team', team_id, {'schedule': schedule_id})
    return redirect(url_for('.team', team_id=team_id, tab='schedule'))


@bp.post('/teams/<int:team_id>/settings')
@login_required
def settings(team_id):
    owner_or_403(team_id)
    name = ' '.join(request.form.get('name', '').split())
    if not 2 <= len(name) <= 150:
        flash('Enter a classroom name of 2–150 characters.', 'error')
    else:
        db.execute('UPDATE teams SET name = %s, description = %s WHERE team_id = %s',
                   (name, request.form.get('description', '').strip()[:500] or None, team_id))
        if request.form.get('new_code') == 'on':
            db.execute('UPDATE teams SET code = %s WHERE team_id = %s', (services.new_code(), team_id))
        flash('Classroom updated.', 'success')
    return redirect(url_for('.team', team_id=team_id, tab='settings'))


@bp.post('/teams/<int:team_id>/delete')
@login_required
def delete(team_id):
    t = owner_or_403(team_id)
    if services.live_session(team_id):
        flash('End the live meeting before deleting the classroom.', 'error')
        return redirect(url_for('.team', team_id=team_id, tab='settings'))
    for f in db.query('SELECT stored_name FROM files WHERE team_id = %s', (team_id,)):
        (Path(current_app.config['UPLOAD_DIR']) / f['stored_name']).unlink(missing_ok=True)
    db.execute('DELETE FROM teams WHERE team_id = %s', (team_id,))
    teamsettings.audit(uid(), 'team_deleted', 'team', None, {'name': t['name']})
    db.log('team_delete', f"Team {t['name']} deleted", user_id=uid())
    flash('Classroom deleted with its meetings, attendance and files.', 'success')
    return redirect(url_for('.index'))


# ----------------------------------------------------------------------
# Attendance register (students × meetings)
# ----------------------------------------------------------------------
def attendance_register(team_id, only_student=None):
    meetings = db.query("""SELECT session_id, title, start_time FROM sessions WHERE team_id = %s AND status = 'ended'
                           ORDER BY start_time""", (team_id,))
    students = db.query("""SELECT u.user_id, u.name, s.roll_no FROM team_members m JOIN users u ON u.user_id = m.user_id
                           JOIN students s ON s.student_id = m.user_id WHERE m.team_id = %s AND m.role = 'member'
                           {} ORDER BY s.roll_no""".format('AND u.user_id = %s' if only_student else ''),
                        (team_id, only_student) if only_student else (team_id,))
    cells = {}
    if meetings:
        ph, ids = db.in_list([m['session_id'] for m in meetings])
        for a in db.query(f'SELECT session_id, student_id, status, attendance_percentage, face_verified FROM attendance WHERE session_id IN ({ph})', ids):
            cells[(a['student_id'], a['session_id'])] = a
    rows = []
    for st in students:
        marks, pct_sum, present = [], 0.0, 0
        for m in meetings:
            a = cells.get((st['user_id'], m['session_id']))
            status = a['status'] if a else 'absent'
            pct = float(a['attendance_percentage']) if a else 0.0
            marks.append({'status': status, 'pct': pct, 'verified': bool(a and a['face_verified'])})
            pct_sum += pct
            present += status == 'present'
        rows.append({'id': st['user_id'], 'name': st['name'], 'roll_no': st['roll_no'], 'marks': marks,
                     'present': present, 'avg': round(pct_sum / len(meetings), 1) if meetings else None})
    return {'meetings': meetings, 'rows': rows}


@bp.get('/teams/<int:team_id>/attendance.csv')
@login_required
def attendance_csv(team_id):
    import csv
    import io
    from flask import Response
    t = owner_or_403(team_id)
    reg = attendance_register(team_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['Roll No', 'Name'] + [f"{m['start_time']:%Y-%m-%d %H:%M} {m['title']}" for m in reg['meetings']] + ['Meetings present', 'Average attendance %'])
    for r in reg['rows']:
        w.writerow([r['roll_no'], r['name']] + [{'present': 'P', 'partial': 'L', 'absent': 'A'}[x['status']] for x in r['marks']]
                   + [r['present'], r['avg'] if r['avg'] is not None else ''])
    name = 'attendance-register-' + ''.join(ch if ch.isalnum() else '-' for ch in t['name'])[:60] + '.csv'
    return Response('\ufeff' + buf.getvalue(), mimetype='text/csv', headers={'Content-Disposition': f'attachment; filename="{name}"'})
