"""
Authentication (report §6.1.8, role-based access).
One sign-in page for everyone: email (or roll number for students) + password.
Passwords are stored only as salted hashes.

  /login     /register?role=instructor|student     /logout
"""
import re
import time
from collections import defaultdict, deque

from flask import current_app, Blueprint, flash, redirect, render_template, request, session, url_for
from pymysql.err import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from . import db
from .security import login as start_session, safe_next

bp = Blueprint('auth', __name__)

EMAIL_RE = re.compile(r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
ROLL_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9\-/]{2,39}$')
AVATAR_COLORS = ['#1d5fbf', '#0f7b6c', '#8a3ffc', '#c2410c', '#b4235a', '#0e7490', '#4d7c0f', '#6d28d9', '#a16207', '#be123c']
_DUMMY_HASH = generate_password_hash('timing-equaliser')     # same work for unknown accounts

_failures = defaultdict(deque)                             # 10 failed sign-ins / 15 min per IP + account
FAIL_LIMIT, FAIL_WINDOW = 10, 15 * 60


def _too_many(key):
    q = _failures[key]
    now = time.time()
    while q and now - q[0] > FAIL_WINDOW:
        q.popleft()
    return len(q) >= FAIL_LIMIT


def validate_password(pw):
    if len(pw) < 8:
        return 'Use at least 8 characters.'
    if not re.search(r'[A-Za-z]', pw) or not re.search(r'\d', pw):
        return 'Include at least one letter and one number.'
    return None


def home_for(role):
    return url_for('shell.activity') if role else url_for('main.index')


@bp.route('/register', methods=['GET', 'POST'])
def register():
    role = request.values.get('role', 'student')
    role = role if role in ('instructor', 'student') else 'student'
    errors, form = {}, request.form
    if request.method == 'POST':
        name = ' '.join(form.get('name', '').split())
        email = form.get('email', '').strip().lower()
        password = form.get('password', '')
        roll_no = form.get('roll_no', '').strip().upper()
        if not 2 <= len(name) <= 120:
            errors['name'] = 'Enter your full name.'
        if not EMAIL_RE.match(email) or len(email) > 190:
            errors['email'] = 'Enter a valid email address.'
        pw_err = validate_password(password)
        if pw_err:
            errors['password'] = pw_err
        if password != form.get('confirm', ''):
            errors['confirm'] = 'Passwords do not match.'
        if role == 'student' and not ROLL_RE.match(roll_no):
            errors['roll_no'] = 'Enter your roll number (letters, digits, - or /).'
        if role == 'student' and not errors and db.one('SELECT 1 FROM students WHERE roll_no = %s', (roll_no,)):
            errors['roll_no'] = 'That roll number is already registered.'
        if not errors:
            color = AVATAR_COLORS[sum(map(ord, email)) % len(AVATAR_COLORS)]
            try:
                uid = db.execute('INSERT INTO users (role, name, email, password_hash, avatar_color) VALUES (%s,%s,%s,%s,%s)',
                                 (role, name, email, generate_password_hash(password), color))
            except IntegrityError:
                errors['email'] = 'That email is already registered. Sign in instead.'
            else:
                try:
                    if role == 'instructor':
                        db.execute('INSERT INTO instructors (instructor_id, department) VALUES (%s,%s)',
                                   (uid, form.get('department', '').strip()[:120] or None))
                    else:
                        db.execute('INSERT INTO students (student_id, roll_no) VALUES (%s,%s)', (uid, roll_no))
                except IntegrityError:
                    db.execute('DELETE FROM users WHERE user_id = %s', (uid,))
                    errors['roll_no'] = 'That roll number is already registered.'
                else:
                    db.log('register', f'{role.title()} account created', user_id=uid)
                    start_session(role, uid, name, color)
                    flash('Welcome to EDUWatch! Your account is ready.', 'success')
                    if role == 'student':
                        flash('Next: register your face so attendance is marked automatically.', 'info')
                        return redirect(url_for('student.face'))
                    return redirect(url_for('teams.index'))
    return render_template('auth/register.html', role=role, errors=errors, form=form)


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('role') and request.method == 'GET':
        return redirect(safe_next(request.args.get('next'), home_for(session['role'])))
    error = None
    identifier = request.form.get('identifier', '').strip()
    if request.method == 'POST':
        password = request.form.get('password', '')
        key = f"{request.remote_addr}|{identifier.lower()}"
        ip_key = f"ip|{request.remote_addr}"
        ip_q = _failures[ip_key]
        while ip_q and time.time() - ip_q[0] > FAIL_WINDOW:
            ip_q.popleft()
        if _too_many(key) or len(ip_q) >= current_app.config.get('LOGIN_IP_FAIL_LIMIT', 50):
            error = 'Too many failed attempts. Wait 15 minutes and try again.'
        elif not identifier or not password:
            error = 'Enter your email (or roll number) and password.'
        else:
            user = db.one("""SELECT u.user_id, u.role, u.name, u.avatar_color, u.password_hash FROM users u
                             LEFT JOIN students s ON s.student_id = u.user_id
                             WHERE u.email = %s OR s.roll_no = %s LIMIT 1""", (identifier.lower(), identifier.upper()))
            ok = check_password_hash(user['password_hash'] if user else _DUMMY_HASH, password)
            if user and ok:
                _failures.pop(key, None)
                db.execute('UPDATE users SET last_login = NOW(), last_seen = NOW() WHERE user_id = %s', (user['user_id'],))
                db.log('login', f"{user['role'].title()} signed in", user_id=user['user_id'])
                start_session(user['role'], user['user_id'], user['name'], user['avatar_color'],
                              remember=request.form.get('remember') == 'on')
                return redirect(safe_next(request.args.get('next'), home_for(user['role'])))
            _failures[key].append(time.time())
            _failures[ip_key].append(time.time())
            error = 'That email/roll number or password is not right.'
    return render_template('auth/login.html', error=error, identifier=identifier)


@bp.post('/logout')
def logout():
    session.clear()
    flash('You have signed out.', 'info')
    return redirect(url_for('auth.login'))
