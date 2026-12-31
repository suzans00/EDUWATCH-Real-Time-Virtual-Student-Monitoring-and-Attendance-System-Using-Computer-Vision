"""
Classroom recording.

The instructor's browser records the whole meeting — all video tiles (or the shared screen with
the speakers), and the mixed audio of everyone — with MediaRecorder, and uploads it to this server
in pieces every few seconds while recording. So:
  • recordings are stored on the EDUWatch server (RECORDINGS_DIR), never on a third-party service;
  • a crash, closed tab or lost connection loses at most a few seconds; the recording is kept and
    marked 'interrupted' (maintenance.py);
  • a full disk or the size limit stops the recording cleanly with an error message.

Access: the team owner (instructor) can watch, download, share with the class and delete.
Students can watch a recording only after the instructor shares it with the team.
Everyone in the meeting sees a "Recording" indicator while it runs.
Each recording keeps until its retention date (team setting), then the file is deleted.
"""
import logging
import os
import re
import shutil
import subprocess
import threading
from datetime import date, timedelta
from pathlib import Path

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, send_file, url_for

from . import db, socketio, teamsettings, webmfix
from .security import login_required, role_required, uid

bp = Blueprint('recordings', __name__)

ACTIVE = ('recording', 'paused')
MIME_EXT = {'video/webm': '.webm', 'video/mp4': '.mp4'}


def rec_dir() -> Path:
    d = Path(current_app.config['RECORDINGS_DIR'])
    d.mkdir(parents=True, exist_ok=True)
    return d


def file_path(rec) -> Path:
    return rec_dir() / (rec['file_name'] or 'missing')


def _file_ok(rec) -> bool:
    """True when the recording's video file is on this server and not empty."""
    try:
        p = file_path(rec)
        return bool(rec['file_name']) and p.is_file() and p.stat().st_size > 0
    except OSError:
        return False


def _day(value):
    """A YYYY-MM-DD filter value, or None when it is empty or not a real date (a typo must not break the page)."""
    try:
        return date.fromisoformat((value or '').strip()).isoformat() if value else None
    except ValueError:
        return None


def _owned(recording_id):
    r = db.one("""SELECT r.*, t.name AS team_name, t.owner_id, s.title AS session_title FROM recordings r
                  JOIN teams t ON t.team_id = r.team_id JOIN sessions s ON s.session_id = r.session_id
                  WHERE r.recording_id = %s""", (recording_id,))
    if not r or r['owner_id'] != uid():
        abort(404)
    return r


def _mine(recording_id):
    """A recording the signed-in user is making (teacher or student): only they can send pieces or stop it."""
    r = db.one("""SELECT r.*, t.name AS team_name, t.owner_id FROM recordings r JOIN teams t ON t.team_id = r.team_id
                  WHERE r.recording_id = %s""", (recording_id,))
    if not r or r['started_by'] != uid():
        abort(404)
    return r


def _manageable(recording_id):
    """The class owner, or the student who made the recording, may delete it."""
    r = db.one("""SELECT r.*, t.name AS team_name, t.owner_id FROM recordings r JOIN teams t ON t.team_id = r.team_id
                  WHERE r.recording_id = %s""", (recording_id,))
    if not r or r['status'] == 'deleted' or uid() not in (r['owner_id'], r['started_by']):
        abort(404)
    return r


def _viewable(recording_id):
    """The class owner and the person who recorded it always; other members only when it is shared with the team."""
    r = db.one("""SELECT r.*, t.name AS team_name, t.owner_id, s.title AS session_title FROM recordings r
                  JOIN teams t ON t.team_id = r.team_id JOIN sessions s ON s.session_id = r.session_id
                  WHERE r.recording_id = %s""", (recording_id,))
    if not r or r['status'] == 'deleted':
        abort(404)
    if uid() in (r['owner_id'], r['started_by']):
        return r
    member = db.one('SELECT 1 FROM team_members WHERE team_id = %s AND user_id = %s', (r['team_id'], uid()))
    if not member or not r['shared_with_team']:
        abort(404)
    return r


def _emit_state(r, status):
    """Tell everyone in the meeting who is recording (each person sees an indicator)."""
    who = db.one('SELECT user_id, name, role FROM users WHERE user_id = %s', (r.get('started_by'),)) if r.get('started_by') else None
    socketio.emit('recording_state', {'recordingId': r['recording_id'], 'status': status,
                                      'by': who['user_id'] if who else None, 'byName': who['name'] if who else '',
                                      'byRole': who['role'] if who else ''}, to=f"meet:{r['session_id']}")


# ============================================================================ recording API (instructor browser)
@bp.post('/api/meetings/<int:session_id>/recordings')
@login_required
def start(session_id):
    """Start a recording of the class. The teacher can always record; a student can when the teacher allows it
    (meeting setting "Students can record"). Each person makes their own recording."""
    from . import classroom
    from .security import current_user
    s = db.one("""SELECT s.session_id, s.title, s.status, s.team_id, t.owner_id FROM sessions s JOIN teams t ON t.team_id = s.team_id
                  JOIN team_members tm ON tm.team_id = s.team_id AND tm.user_id = %s WHERE s.session_id = %s""", (uid(), session_id))
    if not s:
        abort(404)
    is_teacher = s['owner_id'] == uid()
    if not is_teacher and (current_user() or {}).get('role') != 'student':
        abort(403)
    if s['status'] != 'live':
        return jsonify(ok=False, error='The meeting is not live.'), 409
    if not is_teacher and not classroom.settings_for(session_id).get('allowRecord', True):
        return jsonify(ok=False, error='Your teacher has turned off student recording for this class.'), 403
    active = db.one(f"SELECT recording_id FROM recordings WHERE session_id = %s AND started_by = %s AND status IN {ACTIVE}",
                    (session_id, uid()))
    if active:
        return jsonify(ok=False, error='You are already recording this meeting (maybe in another window).', recordingId=active['recording_id']), 409
    data = request.get_json(silent=True) or {}
    mime = (data.get('mime') or 'video/webm').split(';')[0].strip().lower()
    if mime not in MIME_EXT:
        mime = 'video/webm'
    keep = teamsettings.get(s['team_id'])['recording_retention_days']
    title = (data.get('title') or s['title'] or 'Class recording')[:200]
    rid = db.execute("""INSERT INTO recordings (session_id, team_id, started_by, title, file_name, mime, includes_audio, retention_until)
                        VALUES (%s,%s,%s,%s,'',%s,%s,%s)""",
                     (session_id, s['team_id'], uid(), title, mime, int(bool(data.get('audio', True))),
                      date.today() + timedelta(days=int(keep))))
    name = f"team{s['team_id']}/session{session_id}-rec{rid}{MIME_EXT[mime]}"
    (rec_dir() / name).parent.mkdir(parents=True, exist_ok=True)
    (rec_dir() / name).write_bytes(b'')
    db.execute('UPDATE recordings SET file_name = %s WHERE recording_id = %s', (name, rid))
    teamsettings.audit(uid(), 'recording_started', 'recording', rid, {'session': session_id, 'by': 'teacher' if is_teacher else 'student'})
    _emit_state({'recording_id': rid, 'session_id': session_id, 'started_by': uid()}, 'recording')
    return jsonify(ok=True, recordingId=rid, chunkSeconds=4, maxMb=current_app.config['RECORDING_MAX_MB'])


@bp.post('/api/recordings/<int:recording_id>/chunk')
@login_required
def chunk(recording_id):
    r = _mine(recording_id)
    if r['status'] not in ACTIVE:
        return jsonify(ok=False, error=f"Recording is {r['status']}."), 409
    try:
        seq = int(request.args.get('seq', '-1'))
        elapsed = max(0, min(24 * 3600, int(float(request.args.get('elapsed', '0')))))
    except ValueError:
        return jsonify(ok=False, error='Bad chunk.'), 400
    if seq < r['chunks']:
        return jsonify(ok=True, duplicate=True, size=r['size_bytes'])     # retried upload already stored
    if seq > r['chunks']:
        return jsonify(ok=False, error='Missing earlier piece.', expected=r['chunks']), 409
    data = request.get_data(cache=False)
    if not data:
        return jsonify(ok=False, error='Empty chunk.'), 400
    limit = current_app.config['RECORDING_MAX_MB'] * 1024 * 1024
    if r['size_bytes'] + len(data) > limit:
        db.execute("""UPDATE recordings SET status = 'completed', ended_at = NOW(), error = %s WHERE recording_id = %s""",
                   (f"Stopped at the {current_app.config['RECORDING_MAX_MB']} MB size limit", recording_id))
        _emit_state(r, 'completed')
        return jsonify(ok=False, error='Recording size limit reached; the recording was saved and stopped.'), 413
    try:
        with open(file_path(r), 'ab') as fh:
            fh.write(data)
            fh.flush()
    except OSError as exc:
        db.execute("UPDATE recordings SET status = 'failed', ended_at = NOW(), error = %s WHERE recording_id = %s",
                   (f'Storage error: {exc.strerror or exc}'[:255], recording_id))
        current_app.logger.error('Recording %s storage failure: %s', recording_id, exc)
        _emit_state(r, 'failed')
        return jsonify(ok=False, error='The server could not save the recording (storage full or not writable).'), 507
    db.execute("""UPDATE recordings SET chunks = chunks + 1, size_bytes = size_bytes + %s, duration_seconds = GREATEST(duration_seconds, %s),
                  last_chunk_at = NOW() WHERE recording_id = %s""", (len(data), elapsed, recording_id))
    return jsonify(ok=True, size=r['size_bytes'] + len(data))


@bp.post('/api/recordings/<int:recording_id>/state')
@login_required
def state(recording_id):
    r = _mine(recording_id)
    data = request.get_json(silent=True) or {}
    action = data.get('action')
    try:
        elapsed = max(0, min(24 * 3600, int(float(data.get('elapsed') or 0))))
    except (TypeError, ValueError):
        elapsed = 0
    if r['status'] not in ACTIVE:
        return jsonify(ok=False, error=f"Recording is {r['status']}."), 409
    if action == 'pause':
        db.execute("UPDATE recordings SET status = 'paused', last_chunk_at = NOW() WHERE recording_id = %s", (recording_id,))
        status = 'paused'
    elif action == 'resume':
        db.execute("UPDATE recordings SET status = 'recording', last_chunk_at = NOW() WHERE recording_id = %s", (recording_id,))
        status = 'recording'
    elif action == 'stop':
        db.execute("""UPDATE recordings SET status = 'completed', ended_at = NOW(), duration_seconds = GREATEST(duration_seconds, %s)
                      WHERE recording_id = %s""", (elapsed, recording_id))
        status = 'completed'
    else:
        return jsonify(ok=False, error='Unknown action.'), 400
    teamsettings.audit(uid(), f'recording_{action}', 'recording', recording_id)
    if status == 'completed':
        finalize_file(file_path(r))
    _emit_state(r, status)
    return jsonify(ok=True, status=status)


@bp.get('/api/meetings/<int:session_id>/recording')
@login_required
def current(session_id):
    """Recordings running now in this meeting: mine (perhaps from another window) and everyone else's (for the indicator)."""
    rows = db.query(f"""SELECT r.recording_id, r.status, r.started_by, u.name, u.role FROM recordings r
                        JOIN team_members tm ON tm.team_id = r.team_id AND tm.user_id = %s
                        LEFT JOIN users u ON u.user_id = r.started_by
                        WHERE r.session_id = %s AND r.status IN {ACTIVE} ORDER BY r.recording_id""", (uid(), session_id))
    mine = next((r for r in rows if r['started_by'] == uid()), None)
    return jsonify(ok=True, recording={'id': mine['recording_id'], 'status': mine['status']} if mine else None,
                   others=[{'id': r['recording_id'], 'status': r['status'], 'by': r['started_by'], 'byName': r['name'] or '',
                            'byRole': r['role'] or ''} for r in rows if r['started_by'] != uid()])


# ============================================================================ history, playback, download
@bp.get('/recordings')
@login_required
def index():
    from .security import current_user
    team = request.args.get('team', type=int)
    d_from = _day(request.args.get('from'))
    d_to = _day(request.args.get('to'))
    me = current_user()
    where, args = ["r.status <> 'deleted'"], []
    if me['role'] == 'instructor':
        where.append('t.owner_id = %s')
        args.append(uid())
    else:
        where.append('(r.started_by = %s OR (r.shared_with_team = 1 AND EXISTS (SELECT 1 FROM team_members tm '
                     'WHERE tm.team_id = r.team_id AND tm.user_id = %s)))')
        args += [uid(), uid()]
    if team:
        where.append('r.team_id = %s')
        args.append(team)
    if d_from:
        where.append('DATE(r.started_at) >= %s')
        args.append(d_from)
    if d_to:
        where.append('DATE(r.started_at) <= %s')
        args.append(d_to)
    rows = db.query(f"""SELECT r.*, t.name AS team_name, t.color, u.name AS by_name FROM recordings r
                        JOIN teams t ON t.team_id = r.team_id LEFT JOIN users u ON u.user_id = r.started_by
                        WHERE {' AND '.join(where)} ORDER BY r.started_at DESC LIMIT 500""", tuple(args))
    teams = db.query("""SELECT t.team_id, t.name FROM teams t JOIN team_members tm ON tm.team_id = t.team_id
                        WHERE tm.user_id = %s ORDER BY t.name""", (uid(),))
    for r in rows:
        r['has_file'] = _file_ok(r)
    return render_template('recordings/index.html', rows=rows, teams=teams, team=team, d_from=d_from, d_to=d_to,
                           is_owner=me['role'] == 'instructor')


@bp.get('/recordings/<int:recording_id>')
@login_required
def view(recording_id):
    r = _viewable(recording_id)
    r['has_file'] = _file_ok(r)
    r['preparing'] = r['has_file'] and is_preparing(file_path(r))
    return render_template('recordings/view.html', r=r, is_owner=r['owner_id'] == uid(), is_mine=r['started_by'] == uid())


@bp.get('/recordings/<int:recording_id>/file')
@login_required
def media(recording_id):
    r = _viewable(recording_id)
    path = file_path(r)
    if not path.exists():
        abort(404)
    if is_preparing(path):
        return jsonify(ok=False, error='The video is being prepared. Try again in a few seconds.'), 503, {'Retry-After': '3'}
    download = request.args.get('download') == '1'
    if download:
        teamsettings.audit(uid(), 'recording_downloaded', 'recording', recording_id)
    stamp = r['started_at'].strftime('%Y%m%d-%H%M') if r['started_at'] else 'recording'
    name = re.sub(r'[^A-Za-z0-9._-]+', '_', f"{r['team_name']}-{stamp}") + path.suffix
    return send_file(path, mimetype=r['mime'], as_attachment=download, download_name=name, conditional=True, max_age=0)


@bp.post('/recordings/<int:recording_id>/share')
@role_required('instructor')
def share(recording_id):
    r = _owned(recording_id)
    on = 0 if r['shared_with_team'] else 1
    db.execute('UPDATE recordings SET shared_with_team = %s WHERE recording_id = %s', (on, recording_id))
    teamsettings.audit(uid(), 'recording_shared' if on else 'recording_unshared', 'recording', recording_id)
    return redirect(url_for('recordings.view', recording_id=recording_id))


@bp.post('/recordings/<int:recording_id>/delete')
@login_required
def delete(recording_id):
    r = _manageable(recording_id)
    delete_file(r)
    teamsettings.audit(uid(), 'recording_deleted', 'recording', recording_id)
    return redirect(url_for('recordings.index'))


def ffmpeg_path():
    """FFmpeg on the PATH, else the copy that ships with the imageio-ffmpeg package (installed with requirements.txt)."""
    exe = shutil.which('ffmpeg')
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        return exe if exe and Path(exe).exists() else None
    except Exception:  # noqa: BLE001 — package missing or no binary for this system
        return None


_finalizing = set()          # recording files being repaired right now (not served until done)
_fin_lock = threading.Lock()


def is_preparing(path) -> bool:
    with _fin_lock:
        return str(Path(path)) in _finalizing


def finalize_file(path, wait=False):
    """Browser recordings are saved without a length, so players show "0:00"/"∞" and cannot seek.
    Fix the finished file: rewrite it with FFmpeg (adds the length and a seek index); when FFmpeg is not
    available or fails, write the length into the file with webmfix (pure Python). The original is kept on any error.
    Runs in a background thread unless wait=True. Returns how the file was fixed, or a reason it was not."""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return 'empty'
    log = logging.getLogger('eduwatch')

    def work():
        ffmpeg = ffmpeg_path()
        if ffmpeg:
            tmp = path.with_name(path.stem + '.fixed' + path.suffix)
            try:
                subprocess.run([ffmpeg, '-y', '-loglevel', 'error', '-i', str(path), '-c', 'copy', str(tmp)],
                               check=True, timeout=1800, capture_output=True)
                if tmp.exists() and tmp.stat().st_size > 0:
                    os.replace(tmp, path)
                    return 'ffmpeg'
            except Exception as exc:  # noqa: BLE001 — fall back to the pure-Python repair
                log.warning('FFmpeg could not repair %s: %s', path.name, exc)
            finally:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
        try:
            if webmfix.fix(path):
                return 'length-added'
            return 'unchanged'
        except Exception as exc:  # noqa: BLE001 — keep the recording as it is
            log.warning('Could not add the length to %s: %s', path.name, exc)
            return 'failed'

    key = str(path)

    def run():
        with _fin_lock:
            _finalizing.add(key)
        try:
            return work()
        finally:
            with _fin_lock:
                _finalizing.discard(key)

    if wait:
        return run()
    with _fin_lock:
        _finalizing.add(key)          # mark at once, so a page opened right after Stop waits for the repair
    threading.Thread(target=run, name='rec-finalize', daemon=True).start()
    return 'started'


def repair_all():
    """Fix recordings saved earlier without a length (manage.py fix-recordings)."""
    done = []
    for r in db.query("SELECT * FROM recordings WHERE status IN ('completed', 'interrupted') AND size_bytes > 0 ORDER BY recording_id"):
        p = file_path(r)
        if not p.is_file():
            done.append((r['recording_id'], 'file missing'))
            continue
        before = webmfix.seconds(p) if p.suffix == '.webm' else None
        how = 'already fine' if before else finalize_file(p, wait=True)
        secs = webmfix.seconds(p) if p.suffix == '.webm' else None
        if secs:
            db.execute('UPDATE recordings SET duration_seconds = GREATEST(duration_seconds, %s) WHERE recording_id = %s',
                       (int(round(secs)), r['recording_id']))
        done.append((r['recording_id'], how))
    return done


def delete_file(r):
    try:
        file_path(r).unlink(missing_ok=True)
    except OSError:
        pass
    db.execute("UPDATE recordings SET status = 'deleted', size_bytes = 0, ended_at = COALESCE(ended_at, NOW()) WHERE recording_id = %s",
               (r['recording_id'],))


# ============================================================================ maintenance (called every minute)
def maintain():
    """Mark stale recordings as interrupted and delete recordings past their retention date."""
    stale = current_app.config['RECORDING_STALE_SECONDS']
    stale_rows = db.query(f"""SELECT * FROM recordings WHERE status IN {ACTIVE}
                              AND COALESCE(last_chunk_at, started_at) < NOW() - INTERVAL %s SECOND""", (stale,))
    for r in stale_rows:
        db.execute("""UPDATE recordings SET status = 'interrupted', ended_at = COALESCE(last_chunk_at, started_at),
                      error = 'Upload stopped (browser closed or connection lost); the recorded part is kept.'
                      WHERE recording_id = %s""", (r['recording_id'],))
        finalize_file(file_path(r))
        _emit_state(r, 'interrupted')
    expired = db.query("SELECT * FROM recordings WHERE status <> 'deleted' AND status NOT IN ('recording','paused') "
                       "AND retention_until IS NOT NULL AND retention_until < CURDATE()")
    for r in expired:
        delete_file(r)
        teamsettings.audit(None, 'recording_expired', 'recording', r['recording_id'], {'retention_until': r['retention_until']})
    return {'interrupted': len(stale_rows), 'expired': len(expired)}
