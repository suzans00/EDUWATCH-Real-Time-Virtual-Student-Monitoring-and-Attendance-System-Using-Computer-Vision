"""v6.4: recordings get their length even without FFmpeg (webmfix), and earlier ones can be repaired."""
import shutil
from pathlib import Path

import pytest

from app import db, recordings, webmfix
from test_v6 import _class, _meet

FIXTURE = Path(__file__).parent / 'fixtures' / 'mediarecorder.webm'     # a real Chrome MediaRecorder file: no Duration


def _copy(tmp_path, name='rec.webm'):
    p = tmp_path / name
    shutil.copy(FIXTURE, p)
    return p


def test_browser_recording_has_no_length_before_repair():
    info = webmfix.inspect(FIXTURE)
    assert info and info['duration'] is None and info['last'] > 10_000 and not info['has_cues']


def test_length_is_added_and_second_run_changes_nothing(tmp_path):
    p = _copy(tmp_path)
    size = p.stat().st_size
    assert webmfix.fix(p) is True
    assert 14.5 < webmfix.seconds(p) < 15.5
    assert size + 11 <= p.stat().st_size <= size + 18    # an 11-byte Duration, and the Info size written in 8 bytes
    assert webmfix.inspect(p)['last'] == webmfix.inspect(FIXTURE)['last']    # all frames still there
    assert webmfix.fix(p) is False
    assert not list(tmp_path.glob('*.len.webm'))    # no temporary file left behind


def test_interrupted_recording_cut_mid_piece_is_repaired(tmp_path):
    p = tmp_path / 'cut.webm'
    p.write_bytes(FIXTURE.read_bytes()[: int(FIXTURE.stat().st_size * 0.6)])
    assert webmfix.fix(p) is True
    assert 5 < webmfix.seconds(p) < 12


def test_files_it_does_not_understand_are_left_alone(tmp_path):
    for name, data in (('junk.webm', b'not a video at all' * 50), ('empty.webm', b'')):
        p = tmp_path / name
        p.write_bytes(data)
        assert webmfix.fix(p) is False and p.read_bytes() == data


def test_finalize_without_ffmpeg_uses_the_builtin_repair(tmp_path, monkeypatch):
    monkeypatch.setattr(recordings, 'ffmpeg_path', lambda: None)
    p = _copy(tmp_path)
    assert recordings.finalize_file(p, wait=True) == 'length-added'
    assert webmfix.seconds(p) > 14


@pytest.mark.skipif(not recordings.ffmpeg_path(), reason='FFmpeg not available')
def test_finalize_with_ffmpeg(tmp_path):
    p = _copy(tmp_path)
    assert recordings.finalize_file(p, wait=True) == 'ffmpeg'
    assert webmfix.inspect(p)['duration']


def test_broken_ffmpeg_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(recordings, 'ffmpeg_path', lambda: str(tmp_path / 'no-such-ffmpeg.exe'))
    p = _copy(tmp_path)
    assert recordings.finalize_file(p, wait=True) == 'length-added'


def test_repair_all_fixes_earlier_recordings(app, tmp_path, monkeypatch):
    t, ss, tid = _class(app, 'RA', students=0)
    sid = _meet(t, tid)
    monkeypatch.setattr(recordings, 'ffmpeg_path', lambda: None)
    with app.app_context():
        folder = Path(app.config['RECORDINGS_DIR']) / f'team{tid}'
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURE, folder / 'old.webm')
        user = db.one("SELECT user_id FROM users WHERE email = 'ra-i@example.edu'")['user_id']
        rid = db.execute("""INSERT INTO recordings (session_id, team_id, started_by, title, file_name, status, size_bytes, duration_seconds)
                            VALUES (%s,%s,%s,'Old',%s,'completed',%s,3)""", (sid, tid, user, f'team{tid}/old.webm', FIXTURE.stat().st_size))
        result = dict(recordings.repair_all())
        assert result[rid] == 'length-added'
        assert dict(recordings.repair_all())[rid] == 'already fine'
        assert db.one('SELECT duration_seconds FROM recordings WHERE recording_id = %s', (rid,))['duration_seconds'] == 15


def test_control_status_shows_recording_repair(app):
    t, ss, tid = _class(app, 'CS', students=0)
    page = t.get('/control?tab=system').get_data(as_text=True)
    assert 'Recording repair' in page


def test_video_waits_while_it_is_being_prepared(app, monkeypatch):
    t, ss, tid = _class(app, 'PR', students=0)
    sid = _meet(t, tid)
    with app.app_context():
        folder = Path(app.config['RECORDINGS_DIR']) / f'team{tid}'
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURE, folder / 'busy.webm')
        user = db.one("SELECT user_id FROM users WHERE email = 'pr-i@example.edu'")['user_id']
        rid = db.execute("""INSERT INTO recordings (session_id, team_id, started_by, title, file_name, status, size_bytes, duration_seconds)
                            VALUES (%s,%s,%s,'Busy',%s,'completed',%s,15)""", (sid, tid, user, f'team{tid}/busy.webm', FIXTURE.stat().st_size))
        key = str(folder / 'busy.webm')
    recordings._finalizing.add(key)
    try:
        page = t.get(f'/recordings/{rid}').get_data(as_text=True)
        assert 'being prepared' in page and '<video' not in page and 'download=1' not in page
        r = t.get(f'/recordings/{rid}/file')
        assert r.status_code == 503 and r.headers['Retry-After'] == '3'
    finally:
        recordings._finalizing.discard(key)
    assert '<video' in t.get(f'/recordings/{rid}').get_data(as_text=True)
    assert t.get(f'/recordings/{rid}/file').status_code == 200
