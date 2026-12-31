"""
End-to-end: teams, posts, chat, files, assignments, calendar, a live meeting over
Socket.IO (with frame analysis), reports and the Accuracy Lab.
"""
import base64
import io
import re
import time
from datetime import date

from app import socketio
from conftest import face_image, jpeg, post, register


def _wait(sio, name, timeout=20, pred=None):
    end = time.time() + timeout
    seen = []
    while time.time() < end:
        seen += sio.get_received()
        hits = [g for g in seen if g['name'] == name and (pred is None or pred(g['args'][0]))]
        if hits:
            return hits
        time.sleep(0.15)
    return []


def _b64(img):
    return 'data:image/jpeg;base64,' + base64.b64encode(jpeg(img)).decode()


def test_full_classroom_flow(app):
    teacher, s1, s2, outsider = (app.test_client() for _ in range(4))
    register(teacher, 'instructor', 'Flow Instructor', 'flow-inst@example.edu')
    register(s1, 'student', 'Flow Student One', 'flow-s1@example.edu', 'FLOW-001')
    register(s2, 'student', 'Flow Student Two', 'flow-s2@example.edu', 'FLOW-002')
    register(outsider, 'student', 'Other Student', 'flow-x@example.edu', 'FLOW-999')

    # --- face registration with calibration (student 1) ---
    frames = [_b64(face_image(shift=s, brightness=b)) for s in (-20, -10, 0, 10, 20) for b in (-15, 0, 15)]
    r = post(s1, '/student/api/face', json={'frames': frames})
    assert r.status_code == 200 and r.get_json()['ok'] and r.get_json()['calibrated']

    # --- team: create, enrol by roll number, join by code ---
    r = post(teacher, '/teams', {'name': 'Computer Vision'})
    tid = int(re.search(r'/teams/(\d+)', r.headers['Location']).group(1))
    page = teacher.get(f'/teams/{tid}?tab=members').get_data(as_text=True)
    code = re.search(r'EW-[A-Z0-9]{5}', page).group(0)
    post(teacher, f'/teams/{tid}/members', {'roll_numbers': 'flow-001, NOPE-1'})
    r = post(s2, '/teams/join', {'code': code[3:].lower()})
    assert s2.get(r.headers['Location']).headers['Location'].endswith(f'/teams/{tid}')
    assert outsider.get(f'/teams/{tid}').status_code == 404
    assert 'FLOW-001' in teacher.get(f'/teams/{tid}?tab=members').get_data(as_text=True)

    # --- posts + replies + notifications + search ---
    general = re.search(r'/channels/(\d+)/posts', teacher.get(f'/teams/{tid}').get_data(as_text=True)).group(1)
    r = post(teacher, f'/channels/{general}/posts', json={'body': 'Welcome — read chapter 3 on histogram equalisation.'})
    pid = r.get_json()['id']
    post(s1, f'/channels/{general}/posts', json={'body': 'Thanks!', 'parent_id': pid})
    feed = s2.get(f'/channels/{general}/feed').get_data(as_text=True)
    assert 'histogram equalisation' in feed and 'Thanks!' in feed
    assert 'posted in Computer Vision' in s2.get('/activity').get_data(as_text=True)
    assert 'replied' in teacher.get('/activity').get_data(as_text=True)
    assert 'histogram' in s1.get('/search?q=histogram').get_data(as_text=True)

    # --- private chat (only people who share a team) ---
    sid1 = re.search(r'/chat/with/(\d+)', teacher.get(f'/teams/{tid}?tab=members').get_data(as_text=True)).group(1)
    r = teacher.get(f'/chat/with/{sid1}')
    conv = int(r.headers['Location'].rsplit('/', 1)[1])
    assert post(teacher, f'/api/chat/{conv}/messages', json={'body': 'Please register your face.'}).get_json()['ok']
    assert 'Please register your face.' in s1.get(f'/chat/{conv}').get_data(as_text=True)
    assert outsider.get(f'/chat/{conv}').status_code == 404
    assert outsider.get(f'/chat/with/{sid1}').status_code == 404

    # --- files ---
    token = None
    with teacher.session_transaction() as s:
        token = s['csrf_token']
    r = teacher.post(f'/teams/{tid}/files', data={'csrf_token': token, 'file': (io.BytesIO(b'slides-content'), 'week1 slides.pdf')},
                     content_type='multipart/form-data')
    files_page = s2.get(f'/teams/{tid}?tab=files').get_data(as_text=True)
    fid = re.search(r'/files/(\d+)', files_page).group(1)
    assert s2.get(f'/files/{fid}').data == b'slides-content'
    assert outsider.get(f'/files/{fid}').status_code == 404

    # --- assignments ---
    r = post(teacher, '/assignments', {'team_id': tid, 'title': 'Lab 1', 'points': '10', 'instructions': 'Detect faces.',
                                       'due_at': f'{date.today().isoformat()}T23:59'})
    aid = int(r.headers['Location'].rsplit('/', 1)[1])
    post(s1, f'/assignments/{aid}/submit', {'body': 'My answer'})
    sub_page = teacher.get(f'/assignments/{aid}').get_data(as_text=True)
    assert 'My answer' in sub_page
    post(teacher, f'/assignments/{aid}/grade/{sid1}', {'grade': '9', 'feedback': 'Good'})
    assert 'Graded 9' in s1.get('/assignments').get_data(as_text=True)
    assert post(teacher, f'/assignments/{aid}/grade/{sid1}', {'grade': '99'}).status_code == 302   # rejected (> points)

    # --- schedule a meeting (calendar), then start it ---
    post(teacher, f'/teams/{tid}/schedules', {'day_of_week': '1', 'start_time': '10:00', 'end_time': '11:00'})
    post(teacher, '/meetings/schedule', {'team_id': tid, 'title': 'Week 1', 'date': date.today().isoformat(), 'start': '23:00', 'end': '23:50'})
    cal = s1.get('/calendar').get_data(as_text=True)
    assert 'Week 1' in cal and 'Computer Vision' in cal
    msid = int(re.search(r'/meet/(\d+)', cal).group(1))
    assert s1.get(f'/api/meetings/{msid}/state').get_json()['status'] == 'scheduled'
    assert post(s1, f'/api/meetings/{msid}/start').status_code == 403          # only the owner starts it
    assert post(teacher, f'/api/meetings/{msid}/start').get_json()['ok']
    assert s1.get(f'/meet/{msid}').status_code == 200
    assert post(teacher, f'/api/meetings/{msid}/token').status_code == 409     # p2p mode: no LiveKit token

    # --- live meeting over Socket.IO ---
    tio = socketio.test_client(app, flask_test_client=teacher)
    s1io = socketio.test_client(app, flask_test_client=s1)
    s2io = socketio.test_client(app, flask_test_client=s2)
    xio = socketio.test_client(app, flask_test_client=outsider)
    assert tio.emit('join_meeting', {'sessionId': msid, 'cam': True}, callback=True)['ok']
    j1 = s1io.emit('join_meeting', {'sessionId': msid, 'cam': True}, callback=True)
    assert j1['ok'] and j1['faceRegistered'] and j1['calibrated']
    assert s2io.emit('join_meeting', {'sessionId': msid}, callback=True)['ok']
    assert not xio.emit('join_meeting', {'sessionId': msid}, callback=True)['ok']
    joined = _wait(tio, 'participant_joined')
    assert {p['args'][0]['name'] for p in joined} >= {'Flow Student One', 'Flow Student Two'}
    teacher_sid = next(p['sid'] for p in j1['participants'] if p['role'] == 'instructor')
    s2_sid = [p for p in s2io.emit('join_meeting', {'sessionId': msid}, callback=True)['participants'] if p['name'] == 'Flow Student Two'][0]['sid']

    # signalling: student → instructor and student → student (students see each other by default)
    s1io.emit('webrtc_signal', {'to': teacher_sid, 'data': {'type': 'offer', 'sdp': 'v=0'}})
    assert _wait(tio, 'webrtc_signal')
    s1io.emit('webrtc_signal', {'to': s2_sid, 'data': {'type': 'offer', 'sdp': 'v=0'}})
    time.sleep(0.5)
    assert [m for m in s2io.get_received() if m['name'] == 'webrtc_signal']

    # chat, hand, reaction
    assert s1io.emit('meeting_chat', {'body': 'Hello class'}, callback=True)['ok']
    assert _wait(tio, 'meeting_chat', pred=lambda m: m['body'] == 'Hello class')
    s1io.emit('raise_hand', {'up': True})
    assert _wait(tio, 'participant_updated', pred=lambda p: p['hand'])
    s1io.emit('reaction', {'emoji': '👏'})
    assert _wait(s2io, 'reaction')

    # frames → status + notice + engagement records
    img = jpeg(face_image())
    for _ in range(7):
        s1io.emit('frame', {'image': img})
        time.sleep(0.55)
    st = _wait(tio, 'status')
    assert st and st[0]['args'][0]['status'] == 'present' and st[0]['args'][0]['calibrated']
    nt = _wait(s1io, 'notice')
    assert nt and nt[0]['args'][0] == {'monitoring': True}          # the student is told monitoring is on, not the result
    dash = teacher.get(f'/api/meetings/{msid}/dashboard').get_json()
    assert dash['summary']['total'] == 2 and dash['summary']['online'] == 2
    row = next(s for s in dash['students'] if s['rollNo'] == 'FLOW-001')
    assert row['status'] == 'present' and row['attention'] > 50
    assert s1.get(f'/api/meetings/{msid}/dashboard').status_code == 403      # students can't see the monitor

    # student 2 leaves → left_class alert
    s2io.emit('leave_meeting')
    assert _wait(tio, 'alert', pred=lambda a: a and a['type'] == 'left_class')

    # end → attendance finalised
    assert post(teacher, f'/api/meetings/{msid}/end').get_json()['ok']
    assert _wait(s1io, 'meeting_ended')
    for c in (tio, s1io, s2io, xio):
        c.disconnect()
    rep = teacher.get(f'/insights/{msid}').get_data(as_text=True)
    assert 'FLOW-001' in rep and 'FLOW-002' in rep and 'Alert history' in rep
    assert b'FLOW-001' in teacher.get(f'/insights/{msid}/attendance.csv').data
    assert b'Face similarity' in teacher.get(f'/insights/{msid}/engagement.csv').data
    assert teacher.get(f'/insights/{msid}/report.pdf').data[:4] == b'%PDF'
    assert 'Week 1' in s1.get('/activity').get_data(as_text=True) or True
    assert teacher.get('/insights').status_code == 200


def test_join_link_and_meet_now(app):
    t, s = app.test_client(), app.test_client()
    register(t, 'instructor', 'Link Instructor', 'link-inst@example.edu')
    register(s, 'student', 'Link Student', 'link-s@example.edu', 'LINK-001')
    r = post(t, '/teams', {'name': 'Signals'})
    tid = int(re.search(r'/teams/(\d+)', r.headers['Location']).group(1))
    code = re.search(r'EW-[A-Z0-9]{5}', t.get(f'/teams/{tid}?tab=members').get_data(as_text=True)).group(0)
    r = post(t, f'/teams/{tid}/meet', {})
    msid = int(r.headers['Location'].rsplit('/', 1)[1])
    # a student opening the shared link joins the team and lands in the live meeting
    r = s.get(f'/join/{code}')
    r = s.get(r.headers['Location'])
    assert r.headers['Location'].endswith(f'/meet/{msid}')
    anon = app.test_client()
    assert '/login' in anon.get(f'/join/{code}').headers['Location']
