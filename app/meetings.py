"""
Meetings (live classes): start now / schedule, pre-join lobby + meeting page,
LiveKit tokens, the instructor's monitoring API, alerts and ending a meeting.
"""
from datetime import datetime

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for

from . import db, livekit, notify, services
from .security import login_required, uid
from .teams import owner_or_403

bp = Blueprint('meetings', __name__)


def _video_mode():
    return 'livekit' if livekit.enabled() else 'p2p'


def _meeting_or_404(session_id):
    s = services.session_row(session_id)
    if not s:
        abort(404)
    role = services.membership(s['team_id'], uid())
    if not role:
        abort(404)
    s['my_role'] = role
    return s


def _owner_meeting(session_id):
    s = _meeting_or_404(session_id)
    if s['my_role'] != 'owner':
        abort(403)
    return s


@bp.post('/teams/<int:team_id>/meet')
@login_required
def meet_now(team_id):
    t = owner_or_403(team_id)
    title = ' '.join(request.form.get('title', '').split())[:200] or f"{t['name']} — class"
    sid, created = services.create_meeting(team_id, uid(), title, True, _video_mode())
    if created:
        db.log('session_start', f"Meeting started in {t['code']}", user_id=uid(), session_id=sid)
        notify.notify(services.team_student_ids(team_id), 'meeting', f"{t['name']}: meeting started", title,
                      url_for('.meet', session_id=sid), uid())
        from .realtime import emit_post
        emit_post(team_id, {'channelId': services.general_channel(team_id)['channel_id']})
    return redirect(url_for('.meet', session_id=sid))


@bp.post('/meetings/schedule')
@login_required
def schedule():
    try:
        team_id = int(request.form.get('team_id', 0))
        start = datetime.strptime(f"{request.form.get('date')} {request.form.get('start')}", '%Y-%m-%d %H:%M')
        end = datetime.strptime(f"{request.form.get('date')} {request.form.get('end')}", '%Y-%m-%d %H:%M')
    except (TypeError, ValueError):
        flash('Choose a classroom, a date, and start and end times.', 'error')
        return redirect(request.referrer or url_for('calendar.index'))
    t = owner_or_403(team_id)
    if end <= start:
        flash('The end time must be after the start time.', 'error')
        return redirect(request.referrer or url_for('calendar.index'))
    title = ' '.join(request.form.get('title', '').split())[:200] or f"{t['name']} — class"
    sid, _ = services.create_meeting(team_id, uid(), title, False, _video_mode(), start, end)
    notify.notify(services.team_student_ids(team_id), 'meeting', f"{t['name']}: meeting scheduled",
                  f"{title} · {start:%a %d %b, %H:%M}", url_for('.meet', session_id=sid), uid())
    flash(f"Meeting scheduled for {start:%a %d %b at %H:%M}. Students were notified.", 'success')
    return redirect(url_for('calendar.index', date=start.date().isoformat()))


@bp.post('/meetings/<int:session_id>/cancel')
@login_required
def cancel(session_id):
    s = _owner_meeting(session_id)
    if s['status'] != 'scheduled':
        flash('Only a meeting that has not started can be cancelled.', 'error')
    else:
        db.execute("DELETE FROM posts WHERE kind = 'meeting' AND ref_id = %s", (session_id,))
        db.execute('DELETE FROM sessions WHERE session_id = %s', (session_id,))
        notify.notify(services.team_student_ids(s['team_id']), 'meeting', f"{s['team_name']}: meeting cancelled", s['title'], None, uid())
        flash('Meeting cancelled.', 'success')
    return redirect(url_for('calendar.index'))


@bp.get('/meet/<int:session_id>')
@login_required
def meet(session_id):
    s = _meeting_or_404(session_id)
    if s['status'] == 'ended':
        if s['my_role'] == 'owner':
            return redirect(url_for('insights.session_report', session_id=session_id))
        flash('That meeting has ended.', 'info')
        return redirect(url_for('teams.team', team_id=s['team_id']))
    me = db.one('SELECT face_registered, ear_baseline IS NOT NULL AS calibrated FROM students WHERE student_id = %s', (uid(),))
    return render_template('meetings/meet.html', s=s, mode=s['video_mode'], me=me,
                           livekit_url=current_app.config['LIVEKIT_URL'], ice=livekit.ice_servers(),
                           fps=current_app.config['ANALYSIS_FPS'])


@bp.get('/api/meetings/<int:session_id>/state')
@login_required
def state(session_id):
    s = _meeting_or_404(session_id)
    from .realtime import participant_count
    return jsonify(status=s['status'], mode=s['video_mode'], participants=participant_count(session_id))


@bp.post('/api/meetings/<int:session_id>/start')
@login_required
def start(session_id):
    s = _owner_meeting(session_id)
    if s['status'] == 'scheduled':
        services.start_meeting(session_id)
        notify.notify(services.team_student_ids(s['team_id']), 'meeting', f"{s['team_name']}: meeting started", s['title'],
                      url_for('.meet', session_id=session_id), uid())
    return jsonify(ok=True)


@bp.post('/api/meetings/<int:session_id>/token')
@login_required
def token(session_id):
    s = _meeting_or_404(session_id)
    if s['status'] != 'live':
        return jsonify(ok=False, error='The meeting is not live.'), 409
    if s['video_mode'] != 'livekit' or not livekit.enabled():
        return jsonify(ok=False, error='LiveKit is not configured on this server.'), 409
    user = {'id': uid(), 'name': session['name'], 'role': session['role'], 'color': session.get('color')}
    return jsonify(ok=True, url=current_app.config['LIVEKIT_URL'], token=livekit.token_for(session_id, user))


@bp.get('/api/meetings/<int:session_id>/dashboard')
@login_required
def dashboard(session_id):
    _owner_meeting(session_id)
    from .realtime import students_in_class
    return jsonify(services.dashboard(session_id, students_in_class(session_id)))


@bp.post('/api/meetings/<int:session_id>/end')
@login_required
def end(session_id):
    _owner_meeting(session_id)
    from .realtime import close_session
    close_session(session_id)
    services.end_session(session_id)
    return jsonify(ok=True, report=url_for('insights.session_report', session_id=session_id))


@bp.post('/api/alerts/<int:alert_id>/ack')
@login_required
def ack(alert_id):
    a = db.one("""SELECT a.alert_id FROM alerts a JOIN sessions s ON s.session_id = a.session_id
                  JOIN teams t ON t.team_id = s.team_id WHERE a.alert_id = %s AND t.owner_id = %s""", (alert_id, uid()))
    if not a:
        abort(404)
    db.execute('UPDATE alerts SET acknowledged = 1, acknowledged_at = NOW() WHERE alert_id = %s', (alert_id,))
    return jsonify(ok=True)


@bp.post('/api/meetings/<int:session_id>/alerts/ack-all')
@login_required
def ack_all(session_id):
    _owner_meeting(session_id)
    db.execute('UPDATE alerts SET acknowledged = 1, acknowledged_at = NOW() WHERE session_id = %s AND acknowledged = 0', (session_id,))
    return jsonify(ok=True)


@bp.post('/api/meetings/<int:session_id>/whiteboard.png')
@login_required
def board_png(session_id):
    """Save the whiteboard picture to the team's Files and post it in General."""
    s = _owner_meeting(session_id)
    from .teams import save_upload
    f = request.files.get('file')
    if not f or (f.mimetype or '') != 'image/png':
        return jsonify(ok=False, error='Send a PNG image.'), 400
    f.filename = f"Whiteboard - {s['title']} - {datetime.now():%Y-%m-%d %H%M}.png"
    ch = services.general_channel(s['team_id'])
    try:
        fid = save_upload(f, s['team_id'], ch['channel_id'])
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 413
    db.execute("INSERT INTO posts (channel_id, author_id, kind, ref_id, body) VALUES (%s,%s,'file',%s,%s)",
               (ch['channel_id'], uid(), fid, f.filename))
    from .realtime import emit_post
    emit_post(s['team_id'], {'channelId': ch['channel_id']})
    return jsonify(ok=True, fileId=fid)


@bp.post('/api/meetings/<int:session_id>/upload')
@login_required
def meeting_upload(session_id):
    """Share a file in the meeting chat (any member). It is also kept in the team's Files."""
    s = _meeting_or_404(session_id)
    if s['status'] != 'live':
        return jsonify(ok=False, error='The meeting is not live.'), 409
    from .teams import file_info, save_upload
    try:
        fid = save_upload(request.files.get('file'), s['team_id'])
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 413
    if not fid:
        return jsonify(ok=False, error='Choose a file.'), 400
    return jsonify(ok=True, file=file_info(fid))
