"""v7.0: teacher-controlled camera permissions, camera status history and attendance that keeps camera time apart."""
import time

from app import camera, db, services
from conftest import post
from test_classroom import _setup
from test_v6 import _uid
from test_v69 import _drain


def _names(io, seconds=0.3):
    return [e for e in _drain(io, seconds)]


def _dash(msid):
    from app.realtime import students_in_class
    return services.dashboard(msid, students_in_class(msid))


def _p(msid, user_id):
    return camera._find_student(msid, user_id)[0]


def test_reason_is_required_and_one_request_at_a_time(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'CR1')
    assert not aio.emit('cam_request', {'type': 'camera_off', 'reason': ''}, callback=True)['ok']
    assert not aio.emit('cam_request', {'type': 'nonsense', 'reason': 'x' * 10}, callback=True)['ok']
    r = aio.emit('cam_request', {'type': 'camera_off', 'reason': 'Bad internet'}, callback=True)
    assert r['ok']
    again = aio.emit('cam_request', {'type': 'camera_off', 'reason': 'Bad internet'}, callback=True)
    assert not again['ok']                                          # the first is still waiting
    got = _names(tio, 0.5)
    req = [e for e in got if e['name'] == 'camera_request']
    assert req and req[0]['args'][0]['reason'] == 'Bad internet'
    assert not [e for e in _drain(bio) if e['name'] == 'camera_request']   # other students never see it
    with app.app_context():
        row = db.one('SELECT * FROM camera_permission_requests WHERE request_id = %s', (r['id'],))
        assert row['status'] == 'pending' and row['request_type'] == 'camera_off'


def test_only_the_class_teacher_can_decide(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'CR2')
    rid = aio.emit('cam_request', {'type': 'camera_off', 'reason': 'Family member walking around'}, callback=True)['id']
    # another student cannot approve it (enforced on the server, not by hidden buttons)
    assert not bio.emit('cam_decide', {'requestId': rid, 'approve': True}, callback=True)['ok']
    assert not aio.emit('cam_decide', {'requestId': rid, 'approve': True}, callback=True)['ok']
    assert not bio.emit('cam_revoke', {'userId': _uid(app, 'CR2-a@example.edu')}, callback=True)['ok']
    with app.app_context():
        assert db.one('SELECT status FROM camera_permission_requests WHERE request_id = %s', (rid,))['status'] == 'pending'
    assert tio.emit('cam_decide', {'requestId': rid, 'approve': True}, callback=True)['ok']
    assert not tio.emit('cam_decide', {'requestId': rid, 'approve': False}, callback=True)['ok']   # answered once
    with app.app_context():
        row = db.one('SELECT status, teacher_id, reviewed_at FROM camera_permission_requests WHERE request_id = %s', (rid,))
        assert row['status'] == 'approved' and row['teacher_id'] and row['reviewed_at']


def test_approved_off_is_not_unavailable_and_revoke_asks_for_camera(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'CR3')
    a_id = _uid(app, 'CR3-a@example.edu')
    rid = aio.emit('cam_request', {'type': 'camera_off', 'reason': 'Low battery'}, callback=True)['id']
    _drain(aio)
    assert tio.emit('cam_decide', {'requestId': rid, 'approve': True}, callback=True)['ok']
    assert any(e['name'] == 'camera_decision' and e['args'][0]['approved'] for e in _drain(aio, 0.4))
    aio.emit('media_state', {'cam': False})
    aio.emit('cam_report', {'track': 'none'})
    time.sleep(0.3)
    with app.app_context():
        assert _p(msid, a_id)['camStatus'] == 'off_granted'
    # the teacher takes the permission back: the student is asked to turn the camera on (never switched on for them)
    r = tio.emit('cam_revoke', {'userId': a_id}, callback=True)
    assert r['ok'] and r.get('revoked')
    got = {e['name'] for e in _drain(aio, 0.4)}
    assert 'camera_required' in got
    with app.app_context():
        st = _p(msid, a_id)['camStatus']
        assert st in camera.UNAVAILABLE and st != 'active'
        rows = {x['status'] for x in db.query('SELECT status FROM camera_permission_requests WHERE session_id = %s', (msid,))}
        assert {'revoked', 'sent'} <= rows


def test_unauthorized_off_is_flagged_not_sleeping(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'CR4')
    a_id = _uid(app, 'CR4-a@example.edu')
    _drain(aio)
    aio.emit('media_state', {'cam': False})
    got = {e['name'] for e in _drain(aio, 0.4)}
    assert 'camera_required' in got                               # told the teacher must approve
    aio.emit('cam_report', {'track': 'ended'})
    time.sleep(camera.ALERT_AFTER_SECONDS + camera.HEARTBEAT_SECONDS + 1.5)
    with app.app_context():
        assert _p(msid, a_id)['camStatus'] in ('disconnected', 'reconnect_required')
        kinds = {r['type'] for r in db.query('SELECT type FROM alerts WHERE session_id = %s AND student_id = %s', (msid, a_id))}
        assert 'camera_unavailable' in kinds and not kinds & {'sleeping', 'distracted', 'absent'}
        d = _dash(msid)
        me = [s for s in d['students'] if s['id'] == a_id][0]
        assert me['engagement'] == 'unknown'                      # no guess while the camera is unavailable
        assert d['live']['cameraUnavailable'] >= 1


def test_stale_heartbeat_becomes_disconnected(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'CR5')
    a_id = _uid(app, 'CR5-a@example.edu')
    aio.emit('cam_report', {'track': 'live'})
    time.sleep(0.2)
    with app.app_context():
        p = _p(msid, a_id)
        assert p['camStatus'] == 'active'
        p['camSeen'] = time.time() - camera.STALE_SECONDS - 1       # no report for longer than the limit
        camera.refresh(msid, p, notify=False)
        assert p['camStatus'] == 'disconnected'


def test_dashboard_counts_are_real(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'CR6')
    with app.app_context():
        live = _dash(msid)['live']
    assert live['enrolled'] == 2
    assert live['pendingRequests'] == 0
    aio.emit('cam_request', {'type': 'camera_off', 'reason': 'Network is slow'}, callback=True)
    with app.app_context():
        live = _dash(msid)['live']
    assert live['pendingRequests'] == 1
    assert live['threshold'] == 75
    assert sum(live[k] for k in ('present', 'absent', 'cameraUnavailable', 'approvedOff')) <= live['enrolled']


def test_durations_are_stored_when_the_class_ends(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'CR7')
    a_id = _uid(app, 'CR7-a@example.edu')
    rid = aio.emit('cam_request', {'type': 'camera_off', 'reason': 'Power cut soon'}, callback=True)['id']
    tio.emit('cam_decide', {'requestId': rid, 'approve': True}, callback=True)
    aio.emit('media_state', {'cam': False})
    aio.emit('cam_report', {'track': 'none'})
    time.sleep(2.2)
    assert post(t, f'/api/meetings/{msid}/end', json={}).status_code == 200
    with app.app_context():
        a = db.one('SELECT * FROM attendance WHERE session_id = %s AND student_id = %s', (msid, a_id))
        assert a['approved_off_seconds'] >= 1
        # approved camera-off time is not verified presence
        assert a['present_seconds'] == 0 and a['status'] != 'present'
        assert not db.query('SELECT 1 FROM camera_status_logs WHERE session_id = %s AND ended_at IS NULL', (msid,))
    page = t.get(f'/insights/{msid}')
    assert page.status_code == 200
    body = page.get_data(as_text=True)
    assert 'Camera permission history' in body and 'Power cut soon' in body and 'How attendance is calculated' in body
    csv = t.get(f'/insights/{msid}/attendance.csv')
    assert csv.status_code == 200 and 'Camera off approved (s)' in csv.get_data(as_text=True)


def test_camera_log_retention(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'CR8')
    a_id = _uid(app, 'CR8-a@example.edu')
    with app.app_context():
        team = db.one('SELECT team_id FROM sessions WHERE session_id = %s', (msid,))['team_id']
        db.execute("""INSERT INTO camera_status_logs (session_id, team_id, student_id, camera_status, started_at, ended_at, duration_seconds)
                      VALUES (%s,%s,%s,'active', NOW() - INTERVAL 400 DAY, NOW() - INTERVAL 400 DAY, 60)""", (msid, team, a_id))
        before = db.one('SELECT COUNT(*) AS n FROM camera_status_logs WHERE session_id = %s', (msid,))['n']
        camera.purge_old(365)
        after = db.one('SELECT COUNT(*) AS n FROM camera_status_logs WHERE session_id = %s', (msid,))['n']
        assert after == before - 1
        assert camera.purge_old(0) == 0                              # 0 = keep everything


def test_ui_says_classrooms_not_teams(app):
    t, _, tid, msid, ios, joins, sids = _setup(app, 'CR9')
    body = t.get('/teams').get_data(as_text=True)
    assert 'Classrooms' in body
    assert '>Teams<' not in body
