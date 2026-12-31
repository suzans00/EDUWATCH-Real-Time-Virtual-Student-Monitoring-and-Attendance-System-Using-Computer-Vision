"""v6.2: simple front page, class-code join, Recordings page robustness, student table data, friendly 500 page."""
from app import db
from conftest import post
from test_v6 import _class, _meet


def test_front_page_is_the_original_landing_page(client):
    r = client.get('/')
    page = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "Know who's really there" in page                    # the original landing page
    assert 'For instructors' in page and 'Join as a student' in page and 'Start teaching' in page and '>Sign in<' in page
    assert 'Meeting ID' not in page and 'Desktop app' not in page
    r = client.get('/about')
    assert r.status_code == 301 and r.headers['Location'].endswith('/')    # one front page, old address still works


def test_login_page_names_the_role(client):
    assert 'Teacher sign in' in client.get('/login?role=instructor').get_data(as_text=True)
    assert 'Student sign in' in client.get('/login?role=student').get_data(as_text=True)
    assert '>Sign in<' in client.get('/login').get_data(as_text=True)


def test_class_code_box(client):
    r = client.get('/join?code= ew-7k2qf ')
    assert r.status_code == 302 and r.headers['Location'].endswith('/join/EW-7K2QF')
    r = client.get('/join?code=')
    assert r.status_code == 302 and r.headers['Location'].endswith('/')


def test_recordings_page_survives_bad_filters_and_missing_files(app):
    t, ss, tid = _class(app, 'RP', students=1)
    sid = _meet(t, tid)
    with app.app_context():
        user = db.one("SELECT user_id FROM users WHERE email = 'rp-i@example.edu'")['user_id']
        rid = db.execute("""INSERT INTO recordings (session_id, team_id, started_by, title, file_name, status, size_bytes, duration_seconds)
                            VALUES (%s,%s,%s,'Lost file','team0/none.webm','completed',12345,61)""", (sid, tid, user))
    for url in ('/recordings', '/recordings?from=bad&to=2026-13-45', '/recordings?team=abc', f'/recordings/{rid}'):
        r = t.get(url)
        assert r.status_code == 200, url
    page = t.get(f'/recordings/{rid}').get_data(as_text=True)
    assert 'missing from the recordings folder' in page and '<video' not in page
    assert 'missing from the recordings folder' in t.get('/recordings').get_data(as_text=True)
    assert t.get(f'/recordings/{rid}/file').status_code == 404


def test_dashboard_gives_joined_time_for_the_student_table(app):
    t, ss, tid = _class(app, 'ST', students=2)
    sid = _meet(t, tid)
    with app.app_context():
        stu = db.one("SELECT user_id FROM users WHERE email = 'st-0@example.edu'")['user_id']
        db.execute("INSERT INTO attendance (session_id, student_id, present_seconds) VALUES (%s,%s,95)", (sid, stu))
    d = t.get(f'/api/meetings/{sid}/dashboard').get_json()
    rows = {s['id']: s for s in d['students']}
    assert rows[stu]['joinedAt'] and rows[stu]['presentSeconds'] == 95
    other = [s for s in d['students'] if s['id'] != stu][0]
    assert other['joinedAt'] is None and other['presentSeconds'] == 0


def test_server_error_shows_a_friendly_page(app):
    from werkzeug.exceptions import InternalServerError
    with app.test_request_context('/'):
        handler = app._find_error_handler(InternalServerError(), [])
        body, code = handler(InternalServerError())
    assert code == 500 and 'logs/errors.log' in body and 'Internal Server Error' not in body


def test_calendar_sends_students_to_the_class_not_the_teacher_report(app):
    t, ss, tid = _class(app, 'CL', students=1)
    sid = _meet(t, tid)
    post(t, f'/api/meetings/{sid}/end', json={})
    page = ss[0].get('/calendar').get_data(as_text=True)
    assert f'/insights/{sid}' not in page
    assert f'/insights/{sid}' in t.get('/calendar').get_data(as_text=True)
