from conftest import csrf, post, register


def test_landing_and_health(client):
    r = client.get('/')
    assert r.status_code == 200 and b'EDUWatch' in r.data
    assert "script-src 'self'" in r.headers['Content-Security-Policy']
    assert client.get('/health').get_json()['database'] == 'connected'


def test_csrf_required(client):
    assert client.post('/login', data={'identifier': 'x', 'password': 'y'}).status_code == 400


def test_register_validation(client):
    token = csrf(client)
    r = client.post('/register?role=student', data={'csrf_token': token, 'role': 'student', 'name': 'A', 'email': 'bad',
                                                     'roll_no': '!', 'password': 'short', 'confirm': 'other'})
    body = r.get_data(as_text=True)
    for msg in ('Enter your full name', 'valid email', 'roll number', '8 characters', 'do not match'):
        assert msg in body


def test_one_sign_in_for_both_roles(client):
    r = register(client, 'instructor', 'Instructor One', 'inst1@example.edu')
    assert r.status_code == 302 and r.headers['Location'].endswith('/teams')
    post(client, '/logout')
    assert client.get('/teams').status_code == 302
    bad = post(client, '/login', {'identifier': 'inst1@example.edu', 'password': 'nope1234'})
    assert b'not right' in bad.data
    ok = post(client, '/login', {'identifier': 'INST1@example.edu', 'password': 'secret123', 'remember': 'on'})
    assert ok.status_code == 302 and ok.headers['Location'].endswith('/activity')


def test_student_register_and_login_by_roll(client):
    r = register(client, 'student', 'Student One', 'stu1@example.edu', 'hce078bct001')
    assert r.headers['Location'].endswith('/student/face')
    dup = register(client, 'student', 'Student Two', 'stu2@example.edu', 'HCE078BCT001')
    assert 'already registered' in dup.get_data(as_text=True)
    post(client, '/logout')
    r = post(client, '/login', {'identifier': 'HCE078BCT001', 'password': 'secret123'})
    assert r.status_code == 302
    assert client.get('/insights').status_code == 403            # instructor-only page


def test_safe_next(client):
    register(client, 'instructor', 'Instructor Next', 'next@example.edu')
    post(client, '/logout')
    r = post(client, '/login?next=//evil.example', {'identifier': 'next@example.edu', 'password': 'secret123'})
    assert r.headers['Location'].endswith('/activity')


def test_livekit_token_is_valid_hs256():
    import base64, hashlib, hmac, json
    from app.livekit import make_token
    tok = make_token('APIkey', 'secret-value', 'u7', 'Name', 'eduwatch-session-3', admin=True, metadata={'userId': 7}, now=1_700_000_000)
    head, body, sig = tok.split('.')
    expect = base64.urlsafe_b64encode(hmac.new(b'secret-value', f'{head}.{body}'.encode(), hashlib.sha256).digest()).rstrip(b'=').decode()
    assert sig == expect
    claims = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
    assert claims['iss'] == 'APIkey' and claims['sub'] == 'u7' and claims['video']['room'] == 'eduwatch-session-3'
    assert claims['video']['roomJoin'] and claims['video']['roomAdmin'] and claims['exp'] > claims['nbf']
