"""App shell: Activity feed, notifications API, search and people lookup."""
from flask import Blueprint, jsonify, render_template, request, session, url_for

from . import db, notify
from .security import login_required, uid

bp = Blueprint('shell', __name__)


@bp.app_context_processor
def shell_context():
    if 'user_id' not in session:
        return {}
    try:
        unread = notify.unread_count(session['user_id'])
        chats = db.one("""SELECT COUNT(*) AS n FROM messages m JOIN conversations c ON c.conversation_id = m.conversation_id
                          WHERE (c.user_low = %s OR c.user_high = %s) AND m.sender_id <> %s AND m.read_at IS NULL""",
                       (session['user_id'],) * 3)['n']
    except Exception:  # noqa: BLE001 — never break a page because a badge failed
        unread, chats = 0, 0
    return {'unread_activity': unread, 'unread_chats': int(chats)}


@bp.get('/activity')
@login_required
def activity():
    items = db.query("""SELECT n.*, a.name AS actor_name, a.avatar_color AS actor_color FROM notifications n
                        LEFT JOIN users a ON a.user_id = n.actor_id
                        WHERE n.user_id = %s ORDER BY n.notification_id DESC LIMIT 100""", (uid(),))
    upcoming = db.query("""SELECT s.session_id, s.title, s.status, s.scheduled_start, s.start_time, t.name AS team_name, t.color
                             FROM sessions s JOIN team_members m ON m.team_id = s.team_id AND m.user_id = %s
                             JOIN teams t ON t.team_id = s.team_id
                            WHERE s.status = 'live' OR (s.status = 'scheduled' AND s.scheduled_start >= NOW() - INTERVAL 1 HOUR)
                            ORDER BY s.status = 'live' DESC, s.scheduled_start LIMIT 6""", (uid(),))
    return render_template('shell/activity.html', items=items, upcoming=upcoming)


@bp.post('/api/notifications/read')
@login_required
def mark_read():
    nid = (request.get_json(silent=True) or {}).get('id')
    if nid:
        db.execute('UPDATE notifications SET is_read = 1 WHERE notification_id = %s AND user_id = %s', (nid, uid()))
    else:
        db.execute('UPDATE notifications SET is_read = 1 WHERE user_id = %s AND is_read = 0', (uid(),))
    return jsonify(ok=True, unread=notify.unread_count(uid()))


@bp.get('/api/notifications/unread')
@login_required
def unread():
    return jsonify(unread=notify.unread_count(uid()))


@bp.get('/search')
@login_required
def search():
    q = request.args.get('q', '').strip()[:80]
    teams, people, posts = [], [], []
    if len(q) >= 2:
        like = f'%{q}%'
        teams = db.query("""SELECT t.team_id, t.name, t.code, t.color FROM teams t JOIN team_members m ON m.team_id = t.team_id
                            WHERE m.user_id = %s AND (t.name LIKE %s OR t.code LIKE %s) LIMIT 10""", (uid(), like, like))
        people = _people(q, 15)
        posts = db.query("""SELECT p.post_id, p.body, p.created_at, c.channel_id, c.name AS channel_name, t.team_id, t.name AS team_name,
                                   u.name AS author
                              FROM posts p JOIN channels c ON c.channel_id = p.channel_id JOIN teams t ON t.team_id = c.team_id
                              JOIN team_members m ON m.team_id = t.team_id AND m.user_id = %s
                              JOIN users u ON u.user_id = p.author_id
                             WHERE p.kind = 'message' AND p.body LIKE %s ORDER BY p.post_id DESC LIMIT 20""", (uid(), like))
    return render_template('shell/search.html', q=q, teams=teams, people=people, posts=posts)


def _people(q, limit):
    like = f'%{q}%'
    return db.query("""SELECT DISTINCT u.user_id, u.name, u.role, u.avatar_color, s.roll_no
                         FROM users u LEFT JOIN students s ON s.student_id = u.user_id
                         JOIN team_members a ON a.user_id = u.user_id
                         JOIN team_members b ON b.team_id = a.team_id AND b.user_id = %s
                        WHERE u.user_id <> %s AND (u.name LIKE %s OR u.email LIKE %s OR s.roll_no LIKE %s)
                        ORDER BY u.name LIMIT %s""", (uid(), uid(), like, like, like, limit))


@bp.get('/api/people')
@login_required
def people():
    q = request.args.get('q', '').strip()[:80]
    rows = _people(q, 20) if q else db.query("""SELECT DISTINCT u.user_id, u.name, u.role, u.avatar_color, s.roll_no
                         FROM users u LEFT JOIN students s ON s.student_id = u.user_id
                         JOIN team_members a ON a.user_id = u.user_id
                         JOIN team_members b ON b.team_id = a.team_id AND b.user_id = %s
                        WHERE u.user_id <> %s ORDER BY u.name LIMIT 30""", (uid(), uid()))
    return jsonify([{'id': r['user_id'], 'name': r['name'], 'role': r['role'], 'color': r['avatar_color'],
                     'rollNo': r['roll_no'], 'chat': url_for('chat.start', user_id=r['user_id'])} for r in rows])
