"""Sessions, CSRF protection and role guards."""
import secrets
from functools import wraps

from flask import abort, flash, redirect, request, session, url_for


def init_app(app):
    @app.before_request
    def csrf_protect():
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            token = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token')
            if not token or not secrets.compare_digest(token, session.get('csrf_token', '')):
                abort(400, 'Invalid or missing CSRF token. Reload the page and try again.')

    @app.context_processor
    def inject():
        if 'csrf_token' not in session:
            session['csrf_token'] = secrets.token_urlsafe(32)
        return {'csrf_token': session['csrf_token'], 'current_user': current_user()}


def current_user():
    if 'role' not in session:
        return None
    return {'role': session['role'], 'id': session['user_id'], 'name': session.get('name', ''),
            'color': session.get('color', '#1d5fbf')}


def uid():
    return session.get('user_id')


def login(role, user_id, name, color='#1d5fbf', remember=False):
    csrf = session.get('csrf_token') or secrets.token_urlsafe(32)
    session.clear()                         # new session on login (no fixation)
    session.update(role=role, user_id=user_id, name=name, color=color, csrf_token=csrf)
    session.permanent = bool(remember)


def _deny(role=None):
    if request.path.startswith('/api/') or '/api/' in request.path or request.accept_mimetypes.best == 'application/json':
        abort(401)
    flash('Please sign in to continue.', 'info')
    return redirect(url_for('auth.login', role=role or 'student', next=request.full_path.rstrip('?')))


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if 'role' not in session:
            return _deny()
        return fn(*a, **kw)
    return wrapper


def role_required(role):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if 'role' not in session:
                return _deny(role)
            if session.get('role') != role:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def safe_next(target, fallback):
    if target and target.startswith('/') and not target.startswith('//') and '\\' not in target:
        return target
    return fallback
