"""v6.5: students can record the class for themselves; teacher can turn it off; access rules."""
from app import classroom, db
from conftest import post
from test_v6 import _class, _meet, _uid

H = {'Content-Type': 'application/octet-stream'}


def _hdr(client):
    with client.session_transaction() as s:
        return dict(H, **{'X-CSRF-Token': s.get('csrf_token', '')})


def test_student_records_and_only_they_and_the_teacher_see_it(app):
    t, (a, b), tid = _class(app, 'SR', students=2)
    sid = _meet(t, tid)
    r = post(a, f'/api/meetings/{sid}/recordings', json={})
    assert r.status_code == 200, r.get_data(as_text=True)
    rid = r.get_json()['recordingId']
    assert post(a, f'/api/meetings/{sid}/recordings', json={}).status_code == 409          # one at a time per person
    assert post(t, f'/api/meetings/{sid}/recordings', json={}).status_code == 200          # the teacher can record at the same time
    # the class sees who is recording
    cur = b.get(f'/api/meetings/{sid}/recording').get_json()
    assert cur['recording'] is None and {x['byName'] for x in cur['others']} == {'SR Student A', 'SR Instructor'}
    assert a.get(f'/api/meetings/{sid}/recording').get_json()['recording']['id'] == rid
    # only the student who records can send pieces or stop it
    assert a.post(f'/api/recordings/{rid}/chunk?seq=0&elapsed=4', data=b'\x1a\x45\xdf\xa3abc', headers=_hdr(a)).get_json()['ok']
    assert b.post(f'/api/recordings/{rid}/chunk?seq=1&elapsed=8', data=b'x', headers=_hdr(b)).status_code == 404
    assert t.post(f'/api/recordings/{rid}/chunk?seq=1&elapsed=8', data=b'x', headers=_hdr(t)).status_code == 404
    assert post(a, f'/api/recordings/{rid}/state', json={'action': 'stop', 'elapsed': 4}).get_json()['status'] == 'completed'
    # who can open it
    assert a.get(f'/recordings/{rid}').status_code == 200
    assert t.get(f'/recordings/{rid}').status_code == 200
    assert b.get(f'/recordings/{rid}').status_code == 404
    assert 'SR Student A' in t.get('/recordings').get_data(as_text=True)
    page = a.get('/recordings').get_data(as_text=True)
    assert f'/recordings/{rid}' in page and '>You<' in page
    assert f'/recordings/{rid}' not in b.get('/recordings').get_data(as_text=True)
    # a student cannot share it with the class, but can delete their own
    assert post(a, f'/recordings/{rid}/share', {}).status_code in (302, 403, 404)
    with app.app_context():
        assert db.one('SELECT shared_with_team FROM recordings WHERE recording_id = %s', (rid,))['shared_with_team'] == 0
    assert post(b, f'/recordings/{rid}/delete', {}).status_code == 404
    assert post(a, f'/recordings/{rid}/delete', {}).status_code == 302
    with app.app_context():
        assert db.one('SELECT status FROM recordings WHERE recording_id = %s', (rid,))['status'] == 'deleted'


def test_teacher_can_turn_student_recording_off(app):
    t, (a,), tid = _class(app, 'SO', students=1)
    sid = _meet(t, tid)
    with app.app_context():
        classroom.apply_settings(sid, {'allowRecord': False}, _uid(app, 'so-i@example.edu'), 'Teacher')
        assert classroom.settings_for(sid)['allowRecord'] is False
        assert db.one('SELECT allow_student_record FROM sessions WHERE session_id = %s', (sid,))['allow_student_record'] == 0
    r = post(a, f'/api/meetings/{sid}/recordings', json={})
    assert r.status_code == 403 and 'turned off' in r.get_json()['error']
    assert post(t, f'/api/meetings/{sid}/recordings', json={}).status_code == 200           # the teacher still can


def test_outsiders_cannot_record_a_class(app):
    t, ss, tid = _class(app, 'OU', students=0)
    sid = _meet(t, tid)
    o, (x,), _ = _class(app, 'OX', students=1)
    assert post(x, f'/api/meetings/{sid}/recordings', json={}).status_code == 404


def test_turn_passwords_expire_and_match_coturn_scheme():
    import base64
    import hashlib
    import hmac
    from app.livekit import turn_credentials
    user, pw = turn_credentials('s3cret', 7, 3600, now=1_000_000)
    assert user == '1003600:7'
    assert pw == base64.b64encode(hmac.new(b's3cret', b'1003600:7', hashlib.sha1).digest()).decode()


def test_meeting_page_gives_turn_with_a_short_lived_password(app):
    import json
    import re
    t, ss, tid = _class(app, 'TU', students=0)
    sid = _meet(t, tid)
    app.config.update(TURN_URL='turn:turn.example.edu:3478?transport=udp', TURN_SECRET='abc', TURN_USERNAME='', TURN_PASSWORD='')
    try:
        page = t.get(f'/meet/{sid}').get_data(as_text=True)
    finally:
        app.config.update(TURN_URL='', TURN_SECRET='')
    import html
    raw = html.unescape(re.search(r"data-ice='([^']*)'", page).group(1))
    turn = [s for s in json.loads(raw) if any('turn:' in u for u in s['urls'])][0]
    expiry, user_id = turn['username'].split(':')
    assert int(user_id) == _uid(app, 'tu-i@example.edu') and int(expiry) > 0 and turn['credential']
    assert 'abc' not in page                     # the secret itself never reaches the browser


def test_dim_frames_are_brightened_for_faces_only():
    import numpy as np
    from pathlib import Path
    from app.vision.face import FaceEngine
    eng = FaceEngine(Path(__file__).resolve().parents[1] / 'models', Path('/tmp/none'))
    bright = np.full((240, 320, 3), 170, np.uint8)
    assert eng.for_faces(bright) is bright                                   # bright frames are left alone
    dim = np.full((240, 320, 3), 40, np.uint8)
    out = eng.for_faces(dim)
    assert out is not dim and eng.brightness(out) > eng.brightness(dim) + 20
    for frame in (np.zeros((240, 320, 3), np.uint8), np.full((240, 320, 3), (0, 140, 0), np.uint8)):
        assert eng.detect_prepared(frame)[0] == []                          # no faces invented
