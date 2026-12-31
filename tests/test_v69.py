"""v6.9 maintenance: classroom permissions are the teacher's; students never receive monitoring results."""
import time

from app import classroom, db, socketio
from conftest import face_image, jpeg, post
from test_classroom import _setup
from test_v6 import _uid

TEACHER_ONLY = ('status', 'alert', 'audio_live', 'audio_event', 'room_status', 'room_preview', 'room_device')


def _drain(io, seconds=0.0):
    end, got = time.time() + seconds, []
    while True:
        got += io.get_received()
        if time.time() >= end:
            return got
        time.sleep(0.1)


def test_students_cannot_use_teacher_controls(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'PRM')
    a_id = _uid(app, 'PRM-a@example.edu')
    # the teacher shares the screen; a student must not be able to stop it
    assert tio.emit('screen_start', {}, callback=True)['ok']
    for io in (tio, aio, bio):
        io.get_received()
    attempts = [
        ('meeting_settings', {'allowShare': False, 'monitoring': False, 'allowRecord': False, 'peerVideo': False}),
        ('mute_all', {}),
        ('media_control', {'userId': a_id, 'kind': 'mic', 'on': False}),
        ('nudge_student', {'userId': a_id}),
        ('wb_open', {'on': True}),
        ('poll_create', {'question': 'Hijack?', 'options': ['a', 'b']}),
        ('raise_hand', {'up': False, 'sid': sids['T']}),
        ('screen_stop', {}),
    ]
    before = dict(classroom.settings_for(msid))
    for name, data in attempts:
        r = bio.emit(name, data, callback=True)
        assert not (isinstance(r, dict) and r.get('ok')), f'student could use {name}: {r}'
    time.sleep(0.5)
    assert classroom.settings_for(msid) == before                                  # nothing changed
    got = {e['name'] for e in _drain(aio)}
    assert not got & {'mute_request', 'media_control', 'nudge', 'wb_state', 'poll_new', 'screen_stop_request'}, got
    with classroom._lock:
        assert classroom._screen[msid]['sid'] == sids['T']                         # still presenting


def test_student_http_permissions(app):
    from test_v6 import _class, _meet
    t, (a,), tid = _class(app, 'PRH', students=1)
    sid = _meet(t, tid)
    assert post(a, f'/api/meetings/{sid}/end', json={}).status_code in (403, 404)
    assert a.get(f'/api/meetings/{sid}/dashboard').status_code in (403, 404)
    for url in ('/insights', '/control', f'/insights/{sid}', '/insights/reports'):
        assert a.get(url).status_code in (302, 403, 404), url
    with app.app_context():
        assert db.one('SELECT status FROM sessions WHERE session_id = %s', (sid,))['status'] == 'live'
    assert post(t, f'/api/meetings/{sid}/end', json={}).status_code == 200            # the teacher can


def test_students_receive_no_monitoring_results(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'MON')
    for io in (tio, aio, bio):
        io.get_received()
    frame = jpeg(face_image())
    for _ in range(8):                                        # enough frames for several analysis windows
        aio.emit('frame', {'image': frame})
        time.sleep(0.55)
    time.sleep(1.5)
    student = _drain(aio, 1.0)
    teacher = _drain(tio)
    names = {e['name'] for e in student}
    assert not names & set(TEACHER_ONLY), names
    for e in student:
        if e['name'] == 'notice':
            assert e['args'][0] == {'monitoring': True}       # no status, attention, verified …
        if e['name'] == 'nudge':
            assert 'status' not in e['args'][0]
    assert any(e['name'] == 'status' for e in teacher)        # the teacher still gets everything
    assert not {e['name'] for e in _drain(bio)} & set(TEACHER_ONLY)
    # the join answer carries no monitoring results either
    for key in ('status', 'attention', 'alerts', 'students'):
        assert key not in joins[1]


def test_class_page_hides_attendance_counts_from_students(app):
    from test_v6 import _class, _meet
    t, (a,), tid = _class(app, 'CNT', students=1)
    sid = _meet(t, tid)
    post(t, f'/api/meetings/{sid}/end', json={})
    page = a.get(f'/teams/{tid}?tab=meetings').get_data(as_text=True) + a.get(f'/teams/{tid}').get_data(as_text=True)
    assert ' present<' not in page and 'Report</a>' not in page


def test_camera_off_is_not_scored_as_absent(app):
    import numpy as np
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'COF')
    aio.emit('media_state', {'cam': False})
    black = jpeg(np.zeros((480, 640, 3), np.uint8))      # what a switched-off camera track draws
    answers = [aio.emit('frame', {'image': black}, callback=True) for _ in range(3)]
    assert all(a == {'cameraOff': True} for a in answers)
    for _ in range(25):
        aio.emit('frame', {'image': black})
        time.sleep(0.55)
    time.sleep(1.0)
    with app.app_context():
        assert not db.query('SELECT 1 FROM engagement_records WHERE session_id = %s', (msid,))
        # never "absent", "sleeping" or "distracted": since v7 only a camera alert (off without the teacher's permission)
        kinds = {r['type'] for r in db.query('SELECT type FROM alerts WHERE session_id = %s', (msid,))}
        assert kinds <= {'camera_unavailable'}
    # camera back on: monitoring carries on as before
    aio.emit('media_state', {'cam': True})
    time.sleep(0.2)
    assert aio.emit('frame', {'image': black}, callback=True) != {'cameraOff': True}


def test_dropped_connection_gets_a_grace_time(app):
    app.config['RECONNECT_GRACE_SECONDS'] = 2
    try:
        t, (s1, _), _, msid, (tio, aio, bio), joins, sids = _setup(app, 'GRC')
        a_id = _uid(app, 'GRC-a@example.edu')

        def state():
            with app.app_context():
                row = db.one('SELECT left_at FROM attendance WHERE session_id = %s AND student_id = %s', (msid, a_id))
                n = db.one("SELECT COUNT(*) AS n FROM alerts WHERE session_id = %s AND student_id = %s AND type = 'left_class'",
                           (msid, a_id))['n']
            return row['left_at'], n

        # 1. the connection drops and comes back within the grace time: not "left", no alert, still counted
        aio.disconnect()
        time.sleep(0.3)
        assert state() == (None, 0)
        dash = t.get(f'/api/meetings/{msid}/dashboard').get_json()
        assert next(s for s in dash['students'] if s['id'] == a_id)['online']
        aio2 = socketio.test_client(app, flask_test_client=s1)
        assert aio2.emit('join_meeting', {'sessionId': msid, 'cam': True}, callback=True)['ok']
        time.sleep(2.6)
        assert state() == (None, 0)
        # 2. the connection drops and does not come back: marked as left once the grace time is over
        aio2.disconnect()
        time.sleep(0.3)
        assert state() == (None, 0)
        time.sleep(2.6)
        left, n = state()
        assert left is not None and n == 1
        # 3. pressing Leave is immediate
        aio3 = socketio.test_client(app, flask_test_client=s1)
        assert aio3.emit('join_meeting', {'sessionId': msid}, callback=True)['ok']
        assert state()[0] is None
        aio3.emit('leave_meeting', {})
        time.sleep(0.3)
        assert state()[0] is not None
    finally:
        app.config['RECONNECT_GRACE_SECONDS'] = 30


def test_ending_a_class_clears_its_rooms(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'END')
    assert post(t, f'/api/meetings/{msid}/end', json={}).status_code == 200
    assert any(e['name'] == 'meeting_ended' for e in _drain(aio, 0.5))
    _drain(tio), _drain(bio)
    socketio.emit('meeting_chat', {'body': 'late'}, to=f'meet:{msid}')
    socketio.emit('status', {'x': 1}, to=f'monitor:{msid}')
    time.sleep(0.3)
    assert not _drain(aio) and not _drain(tio)
    with classroom._lock:
        assert not [s for s in classroom._nudge if s in (sids['A'], sids['B'])]


def test_report_has_no_join_time_for_students_who_never_came(app):
    from app import reports
    from test_v6 import _class, _meet
    t, (a, b), tid = _class(app, 'NJT', students=2)
    sid = _meet(t, tid)
    io = socketio.test_client(app, flask_test_client=a)
    assert io.emit('join_meeting', {'sessionId': sid}, callback=True)['ok']
    time.sleep(1.2)
    assert post(t, f'/api/meetings/{sid}/end', json={}).status_code == 200
    with app.app_context():
        rows = {r['roll_no']: r for r in reports.session_data(sid)['attendance']}
    came, never = rows['NJT-0'], rows['NJT-1']
    assert came['joined_at'] is not None and came['left_at'] is not None
    assert never['joined_at'] is None and never['left_at'] is None and never['status'] == 'absent'
