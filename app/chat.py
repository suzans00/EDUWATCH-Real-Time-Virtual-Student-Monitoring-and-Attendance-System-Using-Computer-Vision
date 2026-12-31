"""Private 1:1 chat between people who share a team (real-time via Socket.IO)."""
from flask import Blueprint, abort, jsonify, redirect, render_template, request, session, url_for

from . import db, services, socketio
from .security import login_required, uid

bp = Blueprint('chat', __name__)


def _conversations():
    return db.query("""
        SELECT c.conversation_id, c.last_message_at, u.user_id, u.name, u.role, u.avatar_color,
               (SELECT body FROM messages m WHERE m.conversation_id = c.conversation_id ORDER BY m.message_id DESC LIMIT 1) AS last_body,
               (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.conversation_id AND m.sender_id <> %s AND m.read_at IS NULL) AS unread
          FROM conversations c
          JOIN users u ON u.user_id = IF(c.user_low = %s, c.user_high, c.user_low)
         WHERE c.user_low = %s OR c.user_high = %s
         ORDER BY COALESCE(c.last_message_at, c.created_at) DESC""", (uid(),) * 4)


def _conversation_or_404(cid):
    c = db.one('SELECT * FROM conversations WHERE conversation_id = %s AND (user_low = %s OR user_high = %s)', (cid, uid(), uid()))
    if not c:
        abort(404)
    other = c['user_high'] if c['user_low'] == uid() else c['user_low']
    c['other'] = db.one("""SELECT u.user_id, u.name, u.role, u.avatar_color, u.last_seen, s.roll_no FROM users u
                           LEFT JOIN students s ON s.student_id = u.user_id WHERE u.user_id = %s""", (other,))
    return c


@bp.get('/chat')
@login_required
def index():
    convs = _conversations()
    if convs and request.args.get('list') != '1':
        return redirect(url_for('.view', conversation_id=convs[0]['conversation_id']))
    return render_template('chat/index.html', convs=convs, c=None, messages=[])


@bp.get('/chat/with/<int:user_id>')
@login_required
def start(user_id):
    if user_id == uid() or not services.share_team(uid(), user_id):
        abort(404)
    low, high = sorted((uid(), user_id))
    db.execute('INSERT IGNORE INTO conversations (user_low, user_high) VALUES (%s,%s)', (low, high))
    c = db.one('SELECT conversation_id FROM conversations WHERE user_low = %s AND user_high = %s', (low, high))
    return redirect(url_for('.view', conversation_id=c['conversation_id']))


@bp.get('/chat/<int:conversation_id>')
@login_required
def view(conversation_id):
    c = _conversation_or_404(conversation_id)
    db.execute('UPDATE messages SET read_at = NOW() WHERE conversation_id = %s AND sender_id <> %s AND read_at IS NULL',
               (conversation_id, uid()))
    msgs = db.query("""SELECT * FROM (SELECT m.* FROM messages m WHERE m.conversation_id = %s ORDER BY m.message_id DESC LIMIT 200) x
                       ORDER BY message_id""", (conversation_id,))
    from .teams import file_info
    for m in msgs:
        m['file'] = file_info(m.get('file_id'))
    return render_template('chat/index.html', convs=_conversations(), c=c, messages=msgs)


@bp.post('/api/chat/<int:conversation_id>/messages')
@login_required
def send(conversation_id):
    c = _conversation_or_404(conversation_id)
    data = request.get_json(silent=True) or request.form
    body = (data.get('body') or '').strip()
    fid = None
    upload = request.files.get('file')
    if upload and upload.filename:
        from .teams import save_upload
        try:
            fid = save_upload(upload, None)               # private file: only the two people in this chat can open it
        except ValueError as exc:
            return jsonify(ok=False, error=str(exc)), 413
    if (not body and not fid) or len(body) > 4000:
        return jsonify(ok=False, error='Write a message (up to 4000 characters) or attach a file.'), 400
    mid = db.execute('INSERT INTO messages (conversation_id, sender_id, body, file_id) VALUES (%s,%s,%s,%s)',
                     (conversation_id, uid(), body, fid))
    db.execute('UPDATE conversations SET last_message_at = NOW() WHERE conversation_id = %s', (conversation_id,))
    m = db.one('SELECT * FROM messages WHERE message_id = %s', (mid,))
    from .teams import file_info
    out = {'id': mid, 'conversationId': conversation_id, 'senderId': uid(), 'senderName': session['name'],
           'senderColor': session.get('color'), 'body': body or '📎 File', 'file': file_info(fid), 'at': m['created_at'].isoformat()}
    for u in (uid(), c['other']['user_id']):
        socketio.emit('chat_message', out, to=f'user:{u}')
    return jsonify(ok=True, message=out)


@bp.post('/api/chat/<int:conversation_id>/read')
@login_required
def read(conversation_id):
    _conversation_or_404(conversation_id)
    db.execute('UPDATE messages SET read_at = NOW() WHERE conversation_id = %s AND sender_id <> %s AND read_at IS NULL',
               (conversation_id, uid()))
    return jsonify(ok=True)


@bp.post('/api/chat/<int:conversation_id>/typing')
@login_required
def typing(conversation_id):
    c = _conversation_or_404(conversation_id)
    socketio.emit('chat_typing', {'conversationId': conversation_id, 'name': session['name']}, to=f"user:{c['other']['user_id']}")
    return jsonify(ok=True)
