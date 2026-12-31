"""Activity feed: store a notification and push it live to the user's open tabs."""
from . import db, socketio


def notify(user_ids, kind, title, body=None, link=None, actor_id=None):
    sent = 0
    for u in {int(x) for x in user_ids if x}:
        if actor_id and u == int(actor_id):
            continue                       # never notify people about their own actions
        nid = db.execute('INSERT INTO notifications (user_id, actor_id, kind, title, body, link) VALUES (%s,%s,%s,%s,%s,%s)',
                         (u, actor_id, kind[:30], title[:200], (body or '')[:300] or None, (link or '')[:255] or None))
        socketio.emit('notification', {'id': nid, 'kind': kind, 'title': title[:200], 'body': (body or '')[:300], 'link': link},
                      to=f'user:{u}')
        sent += 1
    return sent


def unread_count(user_id):
    r = db.one('SELECT COUNT(*) AS n FROM notifications WHERE user_id = %s AND is_read = 0', (user_id,))
    return int(r['n']) if r else 0
