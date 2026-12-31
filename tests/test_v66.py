"""v6.6: the teacher turns each student's microphone / camera off (locked) or asks them to turn it back on."""
from app import socketio
from test_v6 import _class, _meet, _uid


def _events(client, name):
    return [e['args'][0] for e in client.get_received() if e['name'] == name]


def test_teacher_turns_a_students_mic_and_camera_off_and_back_on(app):
    t, (a, b), tid = _class(app, 'MC', students=2)
    sid = _meet(t, tid)
    tio, aio, bio = (socketio.test_client(app, flask_test_client=c) for c in (t, a, b))
    assert tio.emit('join_meeting', {'sessionId': sid}, callback=True)['ok']
    assert aio.emit('join_meeting', {'sessionId': sid, 'mic': True, 'cam': True}, callback=True)['ok']
    assert bio.emit('join_meeting', {'sessionId': sid, 'mic': True, 'cam': True}, callback=True)['ok']
    a_id = _uid(app, 'mc-0@example.edu')
    for c in (tio, aio, bio):
        c.get_received()

    # off: at once, and only for that student
    assert tio.emit('media_control', {'userId': a_id, 'kind': 'mic', 'on': False}, callback=True)['ok']
    got = _events(aio, 'media_control')
    assert got and got[0]['kind'] == 'mic' and got[0]['on'] is False
    assert not _events(bio, 'media_control')
    upd = [u for u in _events(tio, 'participant_updated') if u['userId'] == a_id][-1]
    assert upd['mic'] is False and upd['micLocked'] is True

    # the student cannot turn it back on by themselves
    aio.emit('media_state', {'mic': True})
    again = _events(aio, 'media_control')
    assert again and again[0]['on'] is False and again[0].get('again')
    upd = [u for u in _events(tio, 'participant_updated') if u['userId'] == a_id][-1]
    assert upd['mic'] is False

    # still locked after leaving and joining again
    aio.disconnect()
    aio = socketio.test_client(app, flask_test_client=a)
    j = aio.emit('join_meeting', {'sessionId': sid, 'mic': True, 'cam': True}, callback=True)
    assert j['locks'] == {'mic': True, 'cam': False} and j['me']['mic'] is False and j['me']['cam'] is True

    # on: the lock is lifted and the student is asked (nothing is switched on for them)
    aio.get_received()
    assert tio.emit('media_control', {'userId': a_id, 'kind': 'mic', 'on': True}, callback=True)['ok']
    ask = _events(aio, 'media_control')
    assert ask and ask[0]['on'] is True
    aio.emit('media_state', {'mic': True})
    upd = [u for u in _events(tio, 'participant_updated') if u['userId'] == a_id][-1]
    assert upd['mic'] is True and upd['micLocked'] is False

    # camera works the same way
    assert tio.emit('media_control', {'userId': a_id, 'kind': 'cam', 'on': False}, callback=True)['ok']
    assert _events(aio, 'media_control')[-1] == {'kind': 'cam', 'on': False, 'by': 'MC Instructor'}


def test_students_cannot_control_others(app):
    t, (a, b), tid = _class(app, 'MS', students=2)
    sid = _meet(t, tid)
    aio, bio = (socketio.test_client(app, flask_test_client=c) for c in (a, b))
    aio.emit('join_meeting', {'sessionId': sid, 'mic': True}, callback=True)
    bio.emit('join_meeting', {'sessionId': sid, 'mic': True}, callback=True)
    bio.get_received()
    r = aio.emit('media_control', {'userId': _uid(app, 'ms-1@example.edu'), 'kind': 'mic', 'on': False}, callback=True)
    assert r['ok'] is False and not _events(bio, 'media_control')


def test_bad_requests_are_refused(app):
    t, (a,), tid = _class(app, 'MB', students=1)
    sid = _meet(t, tid)
    tio = socketio.test_client(app, flask_test_client=t)
    tio.emit('join_meeting', {'sessionId': sid}, callback=True)
    assert tio.emit('media_control', {'userId': 'x', 'kind': 'mic', 'on': False}, callback=True)['ok'] is False
    assert tio.emit('media_control', {'userId': _uid(app, 'mb-0@example.edu'), 'kind': 'speaker', 'on': False}, callback=True)['ok'] is False
    r = tio.emit('media_control', {'userId': _uid(app, 'mb-0@example.edu'), 'kind': 'mic', 'on': False}, callback=True)
    assert r['ok'] is False and 'not in the meeting' in r['error']
