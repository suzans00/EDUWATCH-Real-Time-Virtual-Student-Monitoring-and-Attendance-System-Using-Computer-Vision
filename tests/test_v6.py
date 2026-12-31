"""v6 upgrade: YOLOv8 (ONNX), classroom camera, audio intelligence, recordings, control center,
activity / distraction matrices, baseline vs actual, PDF reports and the database check tool."""
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import cv2
import pytest

from app import db, socketio
from conftest import ROOT, post, register

BUS = ROOT / 'tests' / 'fixtures' / 'bus.jpg'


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


def _class(app, tag, students=2):
    t = app.test_client()
    register(t, 'instructor', f'{tag} Instructor', f'{tag.lower()}-i@example.edu')
    ss = []
    for i in range(students):
        c = app.test_client()
        register(c, 'student', f'{tag} Student {chr(65 + i)}', f'{tag.lower()}-{i}@example.edu', f'{tag}-{i}')
        ss.append(c)
    r = post(t, '/teams', {'name': f'{tag} Class'})
    tid = int(re.search(r'/teams/(\d+)', r.headers['Location']).group(1))
    post(t, f'/teams/{tid}/members', {'roll_numbers': ' '.join(f'{tag}-{i}' for i in range(students))})
    return t, ss, tid


def _meet(t, tid):
    r = post(t, f'/teams/{tid}/meet', {})
    return int(r.headers['Location'].rsplit('/', 1)[1])


def _uid(app, email):
    with app.app_context():
        return db.one('SELECT user_id FROM users WHERE email = %s', (email,))['user_id']


# ============================================================================ YOLOv8 (ONNX via OpenCV)
def test_yolov8_onnx_detects_people_without_pytorch():
    from app.vision.objects import ObjectDetector
    det = ObjectDetector('yolov8n.pt', ROOT / 'models', conf=0.45)
    assert det.ready and det.backend == 'onnx', det.reason
    img = cv2.imread(str(BUS))
    found = det.detect(img)
    people = [o for o in found if o['name'] == 'person']
    assert len(people) >= 3
    assert all(o['confidence'] >= 0.45 for o in found)
    assert all(o['name'] in ('person', 'cell phone', 'book', 'laptop') for o in found)      # only classroom classes
    assert any(o['name'] == 'bus' for o in det.detect(img, classes=None))                 # all COCO classes when asked
    assert len(det.detect(img, conf=0.95)) < len(people)                                   # configurable threshold
    x, y, w, h = people[0]['bbox']
    assert 0 <= x < img.shape[1] and 0 <= y < img.shape[0] and w > 20 and h > 50


def test_room_monitor_tracks_people_and_needs_two_windows():
    from config import Config
    from app.vision import CFG_KEYS
    from app.vision.face import FaceEngine
    from app.vision.objects import ObjectDetector
    from app.vision.room import RoomMonitor, head_turn_ratio, iou
    cfg = {k: getattr(Config, k) for k in CFG_KEYS}
    cfg['YOLO_ENABLED'] = True
    rm = RoomMonitor(cfg, FaceEngine(ROOT / 'models', ROOT / 'dataset'), ObjectDetector('yolov8n.pt', ROOT / 'models'))
    img = cv2.imread(str(BUS))
    res = None
    for i in range(4):
        res = rm.add_frame(img, 1000.0 + i) or res
    assert res is not None and res.detected >= 3
    assert res.attentive + res.distracted + res.unknown == res.detected
    ids = {t['track'] for t in res.tracks}
    for i in range(4, 8):                                   # same people keep their track numbers
        res2 = rm.add_frame(img, 1000.0 + i) or None
    assert {b['track'] for b in rm.last_boxes} == ids
    assert 0 < res.confidence <= 1
    assert iou([0, 0, 10, 10], [5, 0, 10, 10]) == pytest.approx(1 / 3)
    import numpy as np
    frontal = np.zeros(15, np.float32)
    frontal[4:10] = (100, 100, 140, 100, 120, 120)          # right eye, left eye, nose centred
    turned = frontal.copy()
    turned[8] = 140                                          # nose next to the left eye = head turned
    assert abs(head_turn_ratio(frontal)) < 0.05 and abs(head_turn_ratio(turned)) >= 0.5


# ============================================================================ control center + audit
def test_control_center_settings_audit_and_permissions(app):
    t, (a, b), tid = _class(app, 'CTL')
    other = app.test_client()
    register(other, 'instructor', 'CTL Other', 'ctl-other@example.edu')
    assert t.get('/control').status_code == 200
    assert t.get(f'/control?tab=settings&team={tid}').status_code == 200
    for tab in ('people', 'system', 'audit'):
        assert t.get(f'/control?tab={tab}').status_code == 200
    r = post(t, f'/control/team/{tid}/settings', {'yolo_confidence': '0.6', 'audio_sensitivity': '8', 'monitoring_enabled': '1',
                                                   'allow_student_mic': '1', 'base_attentive_pct': '85'})
    assert r.status_code == 302
    with app.app_context():
        st = db.one('SELECT * FROM team_settings WHERE team_id = %s', (tid,))
        assert float(st['yolo_confidence']) == 0.6 and st['audio_sensitivity'] == 8 and st['allow_student_cam'] == 0
        log = db.query("SELECT * FROM audit_log WHERE action = 'team_settings_changed' AND target_id = %s", (tid,))
        assert log and 'yolo_confidence' in log[0]['detail']
    post(t, f'/control/team/{tid}/settings', {'yolo_confidence': '5'})          # out of range → rejected
    with app.app_context():
        assert float(db.one('SELECT yolo_confidence FROM team_settings WHERE team_id = %s', (tid,))['yolo_confidence']) == 0.6
    # someone else's class, and students, are refused
    assert post(other, f'/control/team/{tid}/settings', {'yolo_confidence': '0.3'}).status_code == 404
    assert a.get('/control').status_code == 403
    # a new meeting starts with the team defaults (students' cameras off here)
    msid = _meet(t, tid)
    with app.app_context():
        assert db.one('SELECT allow_student_cam FROM sessions WHERE session_id = %s', (msid,))['allow_student_cam'] == 0
    assert 'Live meetings' in t.get('/control').get_data(as_text=True)


def test_live_controls_pause_monitoring_and_permissions(app):
    t, (a, b), tid = _class(app, 'LIV')
    msid = _meet(t, tid)
    tio, aio = (socketio.test_client(app, flask_test_client=c) for c in (t, a))
    assert tio.emit('join_meeting', {'sessionId': msid}, callback=True)['ok']
    j = aio.emit('join_meeting', {'sessionId': msid, 'cam': True}, callback=True)
    assert j['ok'] and j['settings']['monitoring'] is True and j['settings']['allowMic'] is True
    # Control center: pause monitoring and turn student microphones off
    post(t, f'/control/session/{msid}/settings', {'key': 'monitoring'})
    post(t, f'/control/session/{msid}/settings', {'key': 'allowMic'})
    assert _wait(aio, 'settings', pred=lambda s: s['monitoring'] is False and s['allowMic'] is False)
    from conftest import face_image, jpeg
    assert aio.emit('frame', {'image': jpeg(face_image())}, callback=True) == {'paused': True}
    with app.app_context():
        assert db.query("SELECT 1 FROM audit_log WHERE action = 'meeting_settings_changed' AND target_id = %s", (msid,))
    # in-meeting switch back on
    assert tio.emit('meeting_settings', {'monitoring': True}, callback=True)['settings']['monitoring'] is True
    assert aio.emit('frame', {'image': jpeg(face_image())}, callback=True) != {'paused': True}
    for c in (tio, aio):
        c.disconnect()


# ============================================================================ audio intelligence
def test_audio_stats_teacher_student_room_attribution(app):
    t, (a, b), tid = _class(app, 'AUD')
    msid = _meet(t, tid)
    room_client = app.test_client()
    with t.session_transaction() as s:
        cookie = dict(s)
    with room_client.session_transaction() as s:
        s.update(cookie)                                      # the instructor's second device
    tio, aio, rio = (socketio.test_client(app, flask_test_client=c) for c in (t, a, room_client))
    assert tio.emit('join_meeting', {'sessionId': msid}, callback=True)['ok']
    assert aio.emit('join_meeting', {'sessionId': msid}, callback=True)['ok']
    rj = rio.emit('join_meeting', {'sessionId': msid, 'room': True}, callback=True)
    assert rj['ok'] and rj['room'] is True
    assert _wait(tio, 'room_device', pred=lambda d: d['online'])
    base = {'noise': 0.5, 'silence': 0.5, 'loud': 0, 'muted': 0, 'seconds': 5, 'avgDb': -38, 'peakDb': -20}
    assert tio.emit('audio_stats', dict(base, speech=4.0), callback=True)['ok']
    assert aio.emit('audio_stats', dict(base, speech=2.0), callback=True)['ok']
    assert rio.emit('audio_stats', dict(base, speech=5.0), callback=True)['ok']
    assert not aio.emit('audio_stats', {'speech': 'x'}, callback=True)['ok']               # validated
    live = _wait(tio, 'audio_live', pred=lambda d: d['source'] == 'room')
    split = live[-1]['args'][0]['split']
    assert split['teacherSeconds'] == 4.0 and split['studentSeconds'] == 3.0               # 2 s student + (5 - 4) s room
    with app.app_context():
        rows = {r['source']: r for r in db.query('SELECT * FROM audio_stats WHERE session_id = %s', (msid,))}
        assert float(rows['room']['student_speech_seconds']) == 1.0
        assert float(rows['student']['speech_seconds']) == 2.0
    # teacher-audio analysis switched off for the team → ignored
    post(t, f'/control/team/{tid}/settings', {'analyze_teacher_audio': '0', 'monitoring_enabled': '1', 'audio_analysis': '1',
                                               'analyze_student_audio': '1', 'detect_noise': '1', 'allow_student_cam': '1',
                                               'allow_student_mic': '1', 'yolo_enabled': '1'})
    assert tio.emit('audio_stats', dict(base, speech=4.0), callback=True).get('off')
    # loud sound → noise event for the instructor
    assert aio.emit('audio_stats', dict(base, speech=0, loud=4, noise=4), callback=True)['ok']
    assert _wait(tio, 'audio_event', pred=lambda e: e['type'] == 'noise')
    for c in (tio, aio, rio):
        c.disconnect()


# ============================================================================ classroom camera over Socket.IO
def test_room_camera_frames_reach_instructor_and_database(app):
    from app import vision
    from app.vision.objects import ObjectDetector
    old = vision._detector
    vision._detector = ObjectDetector('yolov8n.pt', ROOT / 'models')
    try:
        t, _, tid = _class(app, 'ROOM', students=1)
        msid = _meet(t, tid)
        cam = app.test_client()
        with t.session_transaction() as s:
            cookie = dict(s)
        with cam.session_transaction() as s:
            s.update(cookie)
        tio, rio = (socketio.test_client(app, flask_test_client=c) for c in (t, cam))
        assert tio.emit('join_meeting', {'sessionId': msid}, callback=True)['ok']
        assert rio.emit('join_meeting', {'sessionId': msid, 'room': True}, callback=True)['ok']
        frame = BUS.read_bytes()
        seen = []
        for _ in range(12):
            r = rio.emit('room_frame', {'image': frame}, callback=True)
            assert r['ok']
            end = time.time() + 1.2
            while time.time() < end and not any(m['name'] == 'room_status' for m in seen):
                seen += tio.get_received()
                time.sleep(0.1)
            if any(m['name'] == 'room_status' for m in seen):
                break
        got = [m for m in seen if m['name'] == 'room_status']
        assert got, 'no room_status received'
        st = got[0]['args'][0]
        assert st['detected'] >= 3 and len(st['tracks']) == st['detected']
        previews = [m['args'][0] for m in seen if m['name'] == 'room_preview']
        assert previews and previews[0]['img'] == frame and len(previews[-1]['boxes']) >= 3
        with app.app_context():
            assert db.one('SELECT COUNT(*) n FROM room_summaries WHERE session_id = %s', (msid,))['n'] >= 1
            assert db.one('SELECT COUNT(*) n FROM room_observations WHERE session_id = %s', (msid,))['n'] >= 3
        # a student cannot be a classroom camera
        for c in (tio, rio):
            c.disconnect()
    finally:
        vision._detector = old


def test_student_cannot_start_room_camera(app):
    t, (a,), tid = _class(app, 'RNO', students=1)
    msid = _meet(t, tid)
    aio = socketio.test_client(app, flask_test_client=a)
    r = aio.emit('join_meeting', {'sessionId': msid, 'room': True}, callback=True)
    assert not r['ok']
    aio.disconnect()


# ============================================================================ recordings
def test_recording_upload_pause_stop_share_and_access(app):
    t, (a, b), tid = _class(app, 'REC')
    outsider = app.test_client()
    register(outsider, 'student', 'REC Outsider', 'rec-out@example.edu', 'REC-OUT')
    msid = _meet(t, tid)
    r = post(t, f'/api/meetings/{msid}/recordings', json={'mime': 'video/webm;codecs=vp8,opus'})
    rid = r.get_json()['recordingId']
    assert post(t, f'/api/meetings/{msid}/recordings', json={}).status_code == 409      # one at a time
    token = post(t, '/teams', {'name': 'x'}) and None
    from conftest import csrf
    h = {'X-CSRF-Token': csrf(t), 'Content-Type': 'application/octet-stream'}
    assert t.post(f'/api/recordings/{rid}/chunk?seq=0&elapsed=4', data=b'\x1a\x45\xdf\xa3part1', headers=h).get_json()['ok']
    assert t.post(f'/api/recordings/{rid}/chunk?seq=0&elapsed=4', data=b'part1', headers=h).get_json()['duplicate']
    assert t.post(f'/api/recordings/{rid}/chunk?seq=5&elapsed=8', data=b'x', headers=h).status_code == 409
    assert post(t, f'/api/recordings/{rid}/state', json={'action': 'pause', 'elapsed': 6}).get_json()['status'] == 'paused'
    assert post(t, f'/api/recordings/{rid}/state', json={'action': 'resume', 'elapsed': 6}).get_json()['status'] == 'recording'
    assert t.post(f'/api/recordings/{rid}/chunk?seq=1&elapsed=9', data=b'part2', headers=h).get_json()['ok']
    assert post(t, f'/api/recordings/{rid}/state', json={'action': 'stop', 'elapsed': 9}).get_json()['status'] == 'completed'
    with app.app_context():
        rec = db.one('SELECT * FROM recordings WHERE recording_id = %s', (rid,))
        assert rec['status'] == 'completed' and rec['chunks'] == 2 and rec['duration_seconds'] == 9
        assert rec['retention_until'] == date.today() + timedelta(days=30)
        path = Path(app.config['RECORDINGS_DIR']) / rec['file_name']
    assert path.read_bytes() == b'\x1a\x45\xdf\xa3part1part2'
    import time
    from app import recordings as _rec
    for _ in range(100):                          # the length repair runs right after Stop; the file is served once it is done
        if not _rec.is_preparing(path):
            break
        time.sleep(0.05)
    assert t.get(f'/recordings/{rid}/file').data == path.read_bytes()
    assert t.get(f'/recordings/{rid}/file', headers={'Range': 'bytes=0-3'}).status_code == 206      # seeking works
    # students: hidden until shared; outsiders never
    assert a.get(f'/recordings/{rid}').status_code == 404
    post(t, f'/recordings/{rid}/share')
    assert a.get(f'/recordings/{rid}').status_code == 200 and a.get(f'/recordings/{rid}/file').status_code == 200
    assert outsider.get(f'/recordings/{rid}/file').status_code == 404
    assert 'REC Class' in t.get('/recordings').get_data(as_text=True)
    assert post(a, f'/recordings/{rid}/delete').status_code in (403, 404)     # refused (404 does not reveal it exists)
    with app.app_context():
        acts = {r['action'] for r in db.query("SELECT action FROM audit_log WHERE target_type = 'recording' AND target_id = %s", (rid,))}
        assert {'recording_started', 'recording_pause', 'recording_resume', 'recording_stop', 'recording_shared'} <= acts
    post(t, f'/recordings/{rid}/delete')
    assert not path.exists() and t.get(f'/recordings/{rid}').status_code == 404


def test_recording_interrupted_expired_and_size_limit(app):
    from app import recordings
    t, _, tid = _class(app, 'RCX', students=1)
    msid = _meet(t, tid)
    r1 = post(t, f'/api/meetings/{msid}/recordings', json={}).get_json()['recordingId']
    with app.app_context():
        db.execute('UPDATE recordings SET last_chunk_at = NOW() - INTERVAL 10 MINUTE, started_at = NOW() - INTERVAL 11 MINUTE WHERE recording_id = %s', (r1,))
        recordings.maintain()
        assert db.one('SELECT status FROM recordings WHERE recording_id = %s', (r1,))['status'] == 'interrupted'
        db.execute('UPDATE recordings SET retention_until = CURDATE() - INTERVAL 1 DAY WHERE recording_id = %s', (r1,))
        out = recordings.maintain()
        assert out['expired'] == 1
        assert db.one('SELECT status FROM recordings WHERE recording_id = %s', (r1,))['status'] == 'deleted'
    r2 = post(t, f'/api/meetings/{msid}/recordings', json={}).get_json()['recordingId']
    from conftest import csrf
    old = app.config['RECORDING_MAX_MB']
    app.config['RECORDING_MAX_MB'] = 0
    try:
        res = t.post(f'/api/recordings/{r2}/chunk?seq=0', data=b'abc', headers={'X-CSRF-Token': csrf(t)})
        assert res.status_code == 413
    finally:
        app.config['RECORDING_MAX_MB'] = old
    with app.app_context():
        row = db.one('SELECT status, error FROM recordings WHERE recording_id = %s', (r2,))
        assert row['status'] == 'completed' and 'limit' in row['error']


# ============================================================================ activity analytics + baseline
def _seed_session(app, tid, msid, students, teacher_id):
    """Realistic stored observations for one ended meeting (what the engine and audio module write)."""
    with app.app_context():
        start = datetime.now() - timedelta(minutes=30)
        db.execute("UPDATE sessions SET status = 'ended', start_time = %s, end_time = %s WHERE session_id = %s",
                   (start, start + timedelta(minutes=20), msid))
        pattern = {students[0]: ['present'] * 300 + ['distracted'] * 100,             # 20 min of 3-s windows
                   students[1]: ['present'] * 100 + ['sleeping'] * 200 + ['absent'] * 100}
        for sid, states in pattern.items():
            db.execute("""INSERT INTO attendance (session_id, student_id, present_seconds, attendance_percentage, status, face_verified)
                          VALUES (%s,%s,1200,100,'present',1) ON DUPLICATE KEY UPDATE present_seconds = 1200, attendance_percentage = 100,
                          status = 'present'""", (msid, sid))
            for i, st in enumerate(states):
                db.execute("""INSERT INTO engagement_records (session_id, student_id, status, attention_score, `timestamp`, source)
                              VALUES (%s,%s,%s,%s,%s,'device')""", (msid, sid, st, 95 if st == 'present' else 20, start + timedelta(seconds=3 * i)))
        for kind, n in (('chat', 3), ('hand', 2), ('poll_vote', 1)):
            for _ in range(n):
                db.execute('INSERT INTO activity_events (session_id, user_id, type) VALUES (%s,%s,%s)', (msid, students[0], kind))
        db.execute("INSERT INTO activity_events (session_id, user_id, type, detail) VALUES (%s,%s,'object','cell phone')", (msid, students[1]))
        db.execute("""INSERT INTO alerts (session_id, student_id, type, severity, message) VALUES (%s,%s,'sleeping','high','x')""", (msid, students[1]))
        db.execute("""INSERT INTO audio_stats (session_id, user_id, source, speech_seconds, window_seconds) VALUES
                      (%s,%s,'instructor',600,1200), (%s,%s,'student',150,1200), (%s,%s,'student',50,1200)""",
                   (msid, teacher_id, msid, students[0], msid, students[1]))


def test_activity_matrices_and_baseline_from_records(app):
    from app import activity
    t, (a, b), tid = _class(app, 'ACT')
    sa, sb, ti = _uid(app, 'act-0@example.edu'), _uid(app, 'act-1@example.edu'), _uid(app, 'act-i@example.edu')
    msid = _meet(t, tid)
    _seed_session(app, tid, msid, [sa, sb], ti)
    today = date.today()
    with app.app_context():
        sm = activity.student_matrix(tid, today - timedelta(days=1), today)
        ra = next(r for r in sm['rows'] if r['student_id'] == sa)
        rb = next(r for r in sm['rows'] if r['student_id'] == sb)
        assert ra['attentive_pct'] == 75.0 and ra['distracted_pct'] == 25.0
        assert rb['sleeping_pct'] == 50.0 and rb['absent_pct'] == 25.0
        assert ra['chat'] == 3 and ra['hand'] == 2 and ra['participation'] == 6
        assert ra['participation_hour'] == pytest.approx(6 / (1200 / 3600), rel=1e-3)
        assert ra['speaking_seconds'] == 150.0 and rb['distraction_events'] == 2      # 1 alert + 1 phone
        m = activity.session_metrics(msid)
        assert m['teacher_talk_pct'] == 75.0 and m['student_talk_pct'] == 25.0       # 600 vs 200 s
        assert m['attentive_pct'] == 50.0                                              # 400 of 800 windows
        dm = activity.distraction_matrix(msid)
        assert dm['columns'] and len(dm['rows']) == 2
        row_b = next(r for r in dm['rows'] if r['student_id'] == sb)
        assert row_b['problems'] > 0 and any(c['state'] == 'sleeping' for c in row_b['cells'])
        pm = activity.period_matrix(tid, today - timedelta(days=1), today)
        assert pm['periods'] and re.match(r'\d{4}-\d\d-\d\d$', pm['periods'][0])
        cmp = activity.baseline_compare(tid, session_id=msid)
        att = next(r for r in cmp['rows'] if r['key'] == 'attentive_pct')
        assert att['baseline'] == 80.0 and att['actual'] == 50.0 and att['deviation'] == -37.5   # (50-80)/80
        # index = Σ w·min(ratio,1.5)/Σw·100 with the default weights
        rows = {r['key']: r for r in cmp['rows']}
        num = sum(r['weight'] * r['ratio'] for r in cmp['rows'] if r['ratio'] is not None)
        den = sum(r['weight'] for r in cmp['rows'] if r['ratio'] is not None)
        assert cmp['index'] == round(num / den * 100, 1)
        assert rows['distraction_hour']['ratio'] == pytest.approx(min(6.0 / rows['distraction_hour']['actual'], 1.5), rel=1e-3)
    for view in ('students', 'daily', 'weekly', 'classroom', 'distraction', 'baseline'):
        r = t.get(f'/insights/team/{tid}/activity?view={view}&session={msid if view != "daily" else ""}')
        assert r.status_code == 200, view
    csv_text = t.get(f'/insights/team/{tid}/activity.csv').get_data(as_text=True)
    assert 'attentive_pct' in csv_text and 'ACT Student A' in csv_text
    assert a.get(f'/insights/team/{tid}/activity').status_code == 403


def test_pdf_reports(app):
    t, (a, b), tid = _class(app, 'PDF')
    sa, sb, ti = _uid(app, 'pdf-0@example.edu'), _uid(app, 'pdf-1@example.edu'), _uid(app, 'pdf-i@example.edu')
    msid = _meet(t, tid)
    _seed_session(app, tid, msid, [sa, sb], ti)
    assert t.get(f'/insights/reports?team={tid}').status_code == 200
    for q in (f'kind=classroom&team={tid}', f'kind=student&team={tid}&student={sa}', 'kind=teacher'):
        r = t.get(f'/insights/reports?{q}')
        assert r.status_code == 200 and r.data[:5] == b'%PDF-', q
        assert len(r.data) > 2000 and b'/Type /Page' in r.data
    assert t.get(f'/insights/reports?kind=student&team={tid}&student=999999').status_code == 302
    with app.app_context():
        kinds = {r['type'] for r in db.query('SELECT type FROM reports WHERE instructor_id = %s', (ti,))}
        assert {'classroom_pdf', 'student_pdf', 'teacher_pdf'} <= kinds


# ============================================================================ database check / fix / backup
def test_db_check_fix_and_backup(app):
    from app import dbtools
    t, (a,), tid = _class(app, 'DBC', students=1)
    sa = _uid(app, 'dbc-0@example.edu')
    msid = _meet(t, tid)
    with app.app_context():
        db.execute("UPDATE sessions SET start_time = NOW() - INTERVAL 2 DAY WHERE session_id = %s", (msid,))
        for _ in range(3):
            db.execute("INSERT INTO alerts (session_id, student_id, type, severity, message, created_at) VALUES (%s,%s,'absent','low','dup','2026-01-01 10:00:00')",
                       (msid, sa))
        db.execute("INSERT INTO meeting_messages (session_id, user_id, body, file_id) VALUES (%s,%s,'x',987654)", (msid, sa))
        report = {i['key']: i for i in dbtools.check()}
        assert report['duplicate_alerts']['count'] >= 2
        assert report['stale_live']['count'] >= 1
        assert report['broken_chat_files']['count'] >= 1
        assert report['missing_indexes']['count'] == 0 and report['missing_tables']['count'] == 0
        users_before = db.one('SELECT COUNT(*) n FROM users')['n']
        path, done = dbtools.fix()
        assert path.exists() and path.stat().st_size > 1000
        text = path.read_text(encoding='utf-8')
        assert 'CREATE TABLE `users`' in text and 'dbc-0@example.edu' in text
        after = {i['key']: i for i in dbtools.check()}
        assert after['duplicate_alerts']['count'] == 0 and after['stale_live']['count'] == 0 and after['broken_chat_files']['count'] == 0
        assert db.one("SELECT COUNT(*) n FROM alerts WHERE session_id = %s AND message = 'dup'", (msid,))['n'] == 1
        assert db.one('SELECT status FROM sessions WHERE session_id = %s', (msid,))['status'] == 'ended'
        assert db.one('SELECT COUNT(*) n FROM users')['n'] == users_before            # no user data lost


# ============================================================================ phone detection improvements
def test_phone_threshold_confirmation_and_model_fallback(tmp_path):
    import shutil
    from app.vision.engine import StudentMonitor
    from app.vision.objects import ObjectDetector
    det = ObjectDetector('yolov8s.pt', ROOT / 'models')
    assert det.ready and det.model_name == 'yolov8s'
    img = cv2.imread(str(BUS))
    low = det.detect(img, conf=0.95, classes=None, class_conf={'person': 0.3})
    assert low and all(o['name'] == 'person' for o in low)            # per-class threshold beats the general one
    # a missing model file falls back to the other shipped model
    shutil.copy(ROOT / 'models' / 'yolov8n.onnx', tmp_path / 'yolov8n.onnx')
    fb = ObjectDetector('yolov8s.pt', tmp_path)
    assert fb.ready and fb.model_name == 'yolov8n'
    # phones: one uncertain sighting is ignored, two in the last three checks count, a very clear one counts at once
    m = StudentMonitor(1, {'YOLO_EVERY': 1})
    phone = lambda c: [{'name': 'cell phone', 'confidence': c, 'bbox': [0, 0, 10, 10]}, {'name': 'book', 'confidence': 0.5, 'bbox': [0, 0, 5, 5]}]
    assert [o['name'] for o in m.confirm_phone(phone(0.4))] == ['book']
    assert [o['name'] for o in m.confirm_phone([])] == []
    assert 'cell phone' in [o['name'] for o in m.confirm_phone(phone(0.4))]       # 2 of last 3
    m2 = StudentMonitor(2, {'YOLO_EVERY': 1})
    assert 'cell phone' in [o['name'] for o in m2.confirm_phone(phone(0.7))]      # clear at once
    m.close()
    m2.close()


def test_detection_test_page(app):
    from app import vision
    from app.vision.objects import ObjectDetector
    old = vision._detector
    vision._detector = ObjectDetector('yolov8s.pt', ROOT / 'models')
    try:
        t, _, _ = _class(app, 'DTT', students=1)
        assert t.get('/control/detect-test').status_code == 200
        from conftest import csrf
        r = t.post('/control/detect-test', data={'image': (open(BUS, 'rb'), 'bus.jpg'), 'conf': '0.4', 'phone': '0.35'},
                   headers={'X-CSRF-Token': csrf(t)}, content_type='multipart/form-data')
        j = r.get_json()
        assert j['ok'] and j['image'].startswith('data:image/jpeg;base64,')
        assert sum(1 for d in j['detections'] if d['name'] == 'person') >= 3 and j['model'] == 'yolov8s'
        bad = t.post('/control/detect-test', data={'image': (__import__('io').BytesIO(b'nope'), 'x.jpg')},
                     headers={'X-CSRF-Token': csrf(t)}, content_type='multipart/form-data')
        assert bad.status_code == 400
    finally:
        vision._detector = old
