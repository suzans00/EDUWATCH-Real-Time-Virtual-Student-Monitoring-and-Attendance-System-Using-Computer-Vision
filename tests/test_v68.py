"""v6.8: students see and hear each other (teacher can turn it off)."""
from app import classroom, socketio
from test_v6 import _class, _meet, _uid


def _join(app, clients, sid):
    ios = [socketio.test_client(app, flask_test_client=c) for c in clients]
    sids = []
    for io in ios:
        r = io.emit('join_meeting', {'sessionId': sid, 'cam': True, 'mic': True}, callback=True)
        assert r['ok']
        sids.append(r['me']['sid'])
    for io in ios:
        io.get_received()
    return ios, sids


def _signals(io):
    return [e['args'][0] for e in io.get_received() if e['name'] == 'webrtc_signal']


def test_students_can_connect_to_each_other_by_default(app):
    t, (a, b), tid = _class(app, 'PV', students=2)
    sid = _meet(t, tid)
    (tio, aio, bio), (ts, as_, bs) = _join(app, [t, a, b], sid)
    with app.app_context():
        assert classroom.settings_for(sid)['peerVideo'] is True
    aio.emit('webrtc_signal', {'to': bs, 'data': {'type': 'offer', 'sdp': 'v=0'}})
    got = _signals(bio)
    assert got and got[0]['from'] == as_ and got[0]['data']['type'] == 'offer'
    # the relay too: student B asks for student A's camera
    assert bio.emit('relay_sub', {'to': as_, 'on': True}, callback=True)['ok']
    assert aio.emit('rv', {'img': b'\xff\xd8jpeg', 'w': 320, 'h': 240}, callback=True)
    frames = [e for e in bio.get_received() if e['name'] == 'rv']
    assert frames and frames[0]['args'][0]['from'] == as_


def test_teacher_can_turn_it_off_and_relayed_video_stops(app):
    t, (a, b), tid = _class(app, 'PO', students=2)
    sid = _meet(t, tid)
    (tio, aio, bio), (ts, as_, bs) = _join(app, [t, a, b], sid)
    assert bio.emit('relay_sub', {'to': as_, 'on': True}, callback=True)['ok']
    with app.app_context():
        classroom.apply_settings(sid, {'peerVideo': False}, _uid(app, 'po-i@example.edu'), 'Teacher')
    for io in (aio, bio):
        s = [e['args'][0] for e in io.get_received() if e['name'] == 'settings']
        assert s and s[-1]['peerVideo'] is False                 # everyone is told at once
    assert not aio.emit('rv', {'img': b'\xff\xd8jpeg', 'w': 320, 'h': 240}, callback=True)   # nobody receives it now
    assert not [e for e in bio.get_received() if e['name'] == 'rv']
    assert bio.emit('relay_sub', {'to': as_, 'on': True}, callback=True)['ok'] is False
    aio.emit('webrtc_signal', {'to': bs, 'data': {'type': 'offer', 'sdp': 'v=0'}})
    assert not _signals(bio)
    # the teacher still connects with every student
    aio.emit('webrtc_signal', {'to': ts, 'data': {'type': 'offer', 'sdp': 'v=0'}})
    assert _signals(tio)
    assert tio.emit('relay_sub', {'to': as_, 'on': True}, callback=True)['ok']
