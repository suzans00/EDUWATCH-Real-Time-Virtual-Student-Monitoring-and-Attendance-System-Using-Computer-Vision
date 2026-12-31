"""Relay, screen share, whiteboard, polls, settings, nudges, lab probe, attendance register, share page, HTTPS certificate."""
import re
import time

from app import socketio
from conftest import face_image, jpeg, post, register


def _wait(sio, name, timeout=8, pred=None):
    end = time.time() + timeout
    seen = []
    while time.time() < end:
        seen += sio.get_received()
        hits = [g for g in seen if g['name'] == name and (pred is None or pred(g['args'][0]))]
        if hits:
            return hits
        time.sleep(0.1)
    return []


def _setup(app, tag):
    t, s1, s2 = app.test_client(), app.test_client(), app.test_client()
    register(t, 'instructor', f'{tag} Instructor', f'{tag}-i@example.edu')
    register(s1, 'student', f'{tag} Student A', f'{tag}-a@example.edu', f'{tag}-A1')
    register(s2, 'student', f'{tag} Student B', f'{tag}-b@example.edu', f'{tag}-B1')
    r = post(t, '/teams', {'name': f'{tag} Team'})
    tid = int(re.search(r'/teams/(\d+)', r.headers['Location']).group(1))
    post(t, f'/teams/{tid}/members', {'roll_numbers': f'{tag}-A1 {tag}-B1'})
    r = post(t, f'/teams/{tid}/meet', {})
    msid = int(r.headers['Location'].rsplit('/', 1)[1])
    ios = [socketio.test_client(app, flask_test_client=c) for c in (t, s1, s2)]
    joins = [io.emit('join_meeting', {'sessionId': msid, 'cam': True}, callback=True) for io in ios]
    assert all(j['ok'] for j in joins)
    sids = {}
    for p in joins[2]['participants']:
        sids[p['name'].split()[-1] if p['role'] == 'student' else 'T'] = p['sid']
    return t, (s1, s2), tid, msid, ios, joins, sids


def test_relay_routing_and_policy(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'RLY')
    assert joins[1]['media']['mode'] in ('auto', 'relay', 'p2p')
    # student A wants the instructor's camera through the relay
    assert aio.emit('relay_sub', {'to': sids['T'], 'on': True}, callback=True)['ok']
    assert _wait(tio, 'relay_demand', pred=lambda d: d['cam'] == 1)
    # students may pull each other's camera ("Students see each other" is on by default) …
    assert aio.emit('relay_sub', {'to': sids['B'], 'on': True}, callback=True)['ok']
    assert aio.emit('relay_sub', {'to': sids['B'], 'on': False}, callback=True)['ok']
    # … but not once the teacher turns it off
    from app import classroom
    with app.app_context():
        classroom.apply_settings(msid, {'peerVideo': False}, None, 'Teacher')
    assert not aio.emit('relay_sub', {'to': sids['B'], 'on': True}, callback=True)['ok']
    # instructor frames reach A only
    frame = jpeg(face_image())
    assert tio.emit('rv', {'img': frame, 'w': 640, 'h': 480}, callback=True)
    got = _wait(aio, 'rv')
    assert got and got[0]['args'][0]['img'] == frame
    assert not [m for m in bio.get_received() if m['name'] == 'rv']
    tio.emit('ra', {'pcm': b'\x7f' * 960})
    assert _wait(aio, 'ra')
    # oversized frames are refused
    assert not tio.emit('rv', {'img': b'0' * 400_000}, callback=True)
    # leaving drops the subscription
    aio.emit('leave_meeting')
    assert _wait(tio, 'relay_demand', pred=lambda d: d['cam'] == 0)
    for c in (tio, aio, bio):
        c.disconnect()


def test_screen_share_permissions_and_late_join(app):
    t, (s1, s2), _, msid, (tio, aio, bio), _, sids = _setup(app, 'SCR')
    # students may share by default
    assert aio.emit('screen_start', {}, callback=True)['ok']
    assert _wait(bio, 'screen_state', pred=lambda s: s['on'])
    assert aio.emit('screen_frame', {'img': b'jpegdata'}, callback=True)
    assert _wait(tio, 'screen_frame')
    # another student can't take over, the instructor can
    assert not bio.emit('screen_start', {}, callback=True)['ok']
    assert tio.emit('screen_start', {}, callback=True)['ok']
    assert _wait(aio, 'screen_stop_request')
    tio.emit('screen_stop')
    # instructor turns student sharing off
    assert tio.emit('meeting_settings', {'allowShare': False}, callback=True)['settings']['allowShare'] is False
    assert _wait(aio, 'settings', pred=lambda s: s['allowShare'] is False)
    r = aio.emit('screen_start', {}, callback=True)
    assert not r['ok'] and 'turned off' in r['error']
    # late joiner receives the current presentation frame
    assert tio.emit('meeting_settings', {'allowShare': True}, callback=True)['ok']
    assert aio.emit('screen_start', {}, callback=True)['ok']
    aio.emit('screen_frame', {'img': b'slide-1'}, callback=True)
    bio.disconnect()
    late = socketio.test_client(app, flask_test_client=s2)
    j = late.emit('join_meeting', {'sessionId': msid}, callback=True)
    assert j['screen'] and j['screen']['name'] == 'SCR Student A'
    got = _wait(late, 'screen_frame', timeout=5)
    assert got and got[0]['args'][0]['img'] == b'slide-1'
    for c in (tio, aio, late):
        c.disconnect()


def test_whiteboard_ops_permissions_and_persistence(app):
    t, _, _, msid, (tio, aio, bio), _, _ = _setup(app, 'WB')
    assert tio.emit('wb_open', {'on': True}, callback=True)['ok']
    assert _wait(aio, 'wb_state', pred=lambda s: s['on'])
    pen = {'id': 'a1', 'tool': 'pen', 'color': '#1d5fbf', 'size': 3, 'pts': [0.1, 0.1, 0.2, 0.25, 0.3, 0.3]}
    assert tio.emit('wb_op', {'op': pen}, callback=True)['ok']
    assert _wait(aio, 'wb_op', pred=lambda m: m['op']['id'] == 'a1')
    # students can't draw until allowed
    stu = {'id': 's1', 'tool': 'rect', 'color': '#c4314b', 'size': 6, 'pts': [0.5, 0.5, 0.7, 0.7]}
    assert not aio.emit('wb_op', {'op': stu}, callback=True)['ok']
    tio.emit('meeting_settings', {'allowDraw': True}, callback=True)
    assert aio.emit('wb_op', {'op': stu}, callback=True)['ok']
    # a student can only remove their own drawing
    aio.emit('wb_op', {'op': {'id': 'r1', 't': 'remove', 'ids': ['a1', 's1']}}, callback=True)
    rem = _wait(tio, 'wb_op', pred=lambda m: m['op'].get('t') == 'remove')
    assert rem[0]['args'][0]['op']['ids'] == ['s1']
    # malformed op refused
    assert not tio.emit('wb_op', {'op': {'id': 'x', 'tool': 'laser', 'pts': []}}, callback=True)['ok']
    # saved to MySQL
    from app import db
    with app.app_context():
        row = db.one('SELECT data FROM whiteboards WHERE session_id = %s', (msid,))
    assert '"a1"' in row['data'] and '"s1"' not in row['data']
    # whiteboard shows in the report after the meeting
    post(t, f'/api/meetings/{msid}/end')
    assert 'data-board=' in t.get(f'/insights/{msid}').get_data(as_text=True)
    for c in (tio, aio, bio):
        c.disconnect()


def test_polls_flow(app):
    t, _, _, msid, (tio, aio, bio), _, _ = _setup(app, 'POL')
    assert not aio.emit('poll_create', {'question': 'Q?', 'options': ['a', 'b']}, callback=True)['ok']   # students can't
    r = tio.emit('poll_create', {'question': 'Which detector is CNN-based?', 'options': ['Haar', 'YuNet', 'LBPH'], 'correct': 1}, callback=True)
    assert r['ok']
    pid = r['poll']['id']
    seen = _wait(aio, 'poll')
    assert seen and seen[0]['args'][0]['correct'] is None              # answer hidden while open
    assert aio.emit('poll_vote', {'pollId': pid, 'option': 1}, callback=True)['ok']
    assert bio.emit('poll_vote', {'pollId': pid, 'option': 0}, callback=True)['ok']
    assert bio.emit('poll_vote', {'pollId': pid, 'option': 1}, callback=True)['ok']     # change of mind
    res = _wait(tio, 'poll_results', pred=lambda p: sum(p['counts']) == 2 and p['counts'][1] == 2)
    assert res
    assert tio.emit('poll_close', {'pollId': pid}, callback=True)['ok']
    closed = _wait(aio, 'poll_closed')
    assert closed[0]['args'][0]['correct'] == 1 and closed[0]['args'][0]['counts'] == [0, 2, 0]
    assert not aio.emit('poll_vote', {'pollId': pid, 'option': 0}, callback=True)['ok']
    post(t, f'/api/meetings/{msid}/end')
    rep = t.get(f'/insights/{msid}').get_data(as_text=True)
    assert 'Which detector is CNN-based?' in rep and '100% right' in rep
    for c in (tio, aio, bio):
        c.disconnect()


def test_manual_and_automatic_nudges(app):
    t, _, _, msid, (tio, aio, bio), joins, sids = _setup(app, 'NDG')
    uid_a = next(p['userId'] for p in joins[2]['participants'] if p['name'] == 'NDG Student A')
    assert tio.emit('nudge_student', {'userId': uid_a}, callback=True)['ok']
    assert _wait(aio, 'nudge', pred=lambda n: n['manual'])
    assert not aio.emit('nudge_student', {'userId': uid_a}, callback=True)['ok']
    # automatic: distracted for longer than NUDGE_SECONDS
    from app import classroom
    app.config['NUDGE_SECONDS'] = 1
    with app.app_context():
        classroom.nudge_check(sids['B'], msid, 'distracted')
        time.sleep(1.1)
        classroom.nudge_check(sids['B'], msid, 'distracted')
    assert _wait(bio, 'nudge', pred=lambda n: not n['manual'])
    app.config['NUDGE_SECONDS'] = 20
    for c in (tio, aio, bio):
        c.disconnect()


def test_attendance_register(app):
    t, (s1, _), tid, msid, (tio, aio, bio), _, _ = _setup(app, 'REG')
    for c in (tio, aio, bio):
        c.disconnect()
    post(t, f'/api/meetings/{msid}/end')
    page = t.get(f'/teams/{tid}?tab=attendance').get_data(as_text=True)
    assert 'REG-A1' in page and 'REG-B1' in page and 'class="mark' in page
    csv = t.get(f'/teams/{tid}/attendance.csv')
    assert csv.status_code == 200 and b'REG-A1' in csv.data
    own = s1.get(f'/teams/{tid}?tab=attendance').get_data(as_text=True)
    assert 'REG-A1' in own and 'REG-B1' not in own                      # students see only themselves
    assert s1.get(f'/teams/{tid}/attendance.csv').status_code == 403


def test_share_page_qr_and_certificate(app, tmp_path):
    c = app.test_client()
    register(c, 'student', 'Share Student', 'share@example.edu', 'SHARE-1')
    page = c.get('/share').get_data(as_text=True)
    assert 'Invite people' in page and 'Port Forwarding' in page
    assert c.get('/qr.svg?u=https://192.168.1.5:5443').data.startswith(b'<?xml')
    assert c.get('/qr.svg?u=javascript:alert(1)').status_code == 400
    from cryptography import x509
    from app.netinfo import ensure_certificate
    cert, key = ensure_certificate(tmp_path, ['203.0.113.7', 'class.example.edu'])
    loaded = x509.load_pem_x509_certificate(cert.read_bytes())
    san = loaded.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert 'class.example.edu' in san.get_values_for_type(x509.DNSName)
    assert '203.0.113.7' in [str(i) for i in san.get_values_for_type(x509.IPAddress)]
    assert ensure_certificate(tmp_path, ['203.0.113.7', 'class.example.edu'])[0].read_bytes() == cert.read_bytes()   # reused


def _png():
    import cv2
    ok, buf = cv2.imencode('.png', face_image()[:60, :60])
    return buf.tobytes()


def test_student_sharing_files_posts_chat_and_meeting(app):
    import io
    t, (s1, s2), tid, msid, (tio, aio, bio), _, sids = _setup(app, 'SHR')
    outsider = app.test_client()
    register(outsider, 'student', 'Outside Student', 'shr-x@example.edu', 'SHR-X1')

    def tok(c):
        with c.session_transaction() as s:
            return s['csrf_token']

    # 1. a student shares notes (image + caption) in the team channel
    general = re.search(r'/channels/(\d+)/posts', s1.get(f'/teams/{tid}').get_data(as_text=True)).group(1)
    r = s1.post(f'/channels/{general}/posts', data={'body': 'My notes from today', 'file': (io.BytesIO(_png()), 'notes.png')},
                headers={'X-CSRF-Token': tok(s1)}, content_type='multipart/form-data')
    assert r.get_json()['ok']
    feed = s2.get(f'/channels/{general}/feed').get_data(as_text=True)
    assert 'My notes from today' in feed and 'notes.png' in feed and 'inline=1' in feed
    fid = re.search(r'/files/(\d+)\?inline=1', feed).group(1)
    img = s2.get(f'/files/{fid}?inline=1')
    assert img.status_code == 200 and img.mimetype == 'image/png' and 'attachment' not in img.headers.get('Content-Disposition', '')
    assert outsider.get(f'/files/{fid}').status_code == 404

    # 2. private chat with a file: only the two people can open it
    sid_b = re.search(r'/chat/with/(\d+)', s1.get(f'/teams/{tid}?tab=members').get_data(as_text=True))
    other = [m for m in re.findall(r'/chat/with/(\d+)', s1.get(f'/teams/{tid}?tab=members').get_data(as_text=True))]
    conv = None
    for uid_ in other:
        page = s1.get(f'/chat/with/{uid_}')
        conv = int(page.headers['Location'].rsplit('/', 1)[1])
        if 'SHR Student B' in s1.get(f'/chat/{conv}').get_data(as_text=True):
            break
    r = s1.post(f'/api/chat/{conv}/messages', data={'body': 'Here is the PDF', 'file': (io.BytesIO(b'%PDF-1.4 notes'), 'notes.pdf')},
                headers={'X-CSRF-Token': tok(s1)}, content_type='multipart/form-data')
    m = r.get_json()['message']
    assert m['file']['name'] == 'notes.pdf'
    assert s2.get(m['file']['url']).data.startswith(b'%PDF')
    assert t.get(m['file']['url']).status_code == 404 and outsider.get(m['file']['url']).status_code == 404
    assert 'notes.pdf' in s2.get(f'/chat/{conv}').get_data(as_text=True)

    # 3. file in the meeting chat
    r = s2.post(f'/api/meetings/{msid}/upload', data={'file': (io.BytesIO(_png()), 'diagram.png')},
                headers={'X-CSRF-Token': tok(s2)}, content_type='multipart/form-data')
    f = r.get_json()['file']
    assert f['image'] and f['preview']
    assert bio.emit('meeting_chat', {'body': 'see diagram', 'fileId': f['id']}, callback=True)['ok']
    got = _wait(tio, 'meeting_chat', pred=lambda x: x.get('file'))
    assert got and got[0]['args'][0]['file']['name'] == 'diagram.png'
    # someone else's file id can't be attached
    assert not aio.emit('meeting_chat', {'fileId': f['id']}, callback=True)['ok']
    assert outsider.post(f'/api/meetings/{msid}/upload', data={'file': (io.BytesIO(b'x'), 'x.txt')},
                         headers={'X-CSRF-Token': tok(outsider) if False else 'x'}, content_type='multipart/form-data').status_code in (400, 404)
    # 4. share panel with join link + QR on the team page (students too)
    page = s1.get(f'/teams/{tid}').get_data(as_text=True)
    assert 'Invite classmates' in page and '/join/' in page and '/qr.svg?u=' in page
    for c in (tio, aio, bio):
        c.disconnect()
