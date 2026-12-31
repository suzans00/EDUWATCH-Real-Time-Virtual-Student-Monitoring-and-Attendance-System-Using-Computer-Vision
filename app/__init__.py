"""EDUWatch Flask application factory."""
import logging
from urllib.parse import urlparse

from flask import Flask, render_template
from flask_socketio import SocketIO
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config

# threading mode: no eventlet/gevent needed (simple on Windows + XAMPP).
socketio = SocketIO(async_mode='threading', max_http_buffer_size=4 * 1024 * 1024, ping_interval=20, ping_timeout=30)
log = logging.getLogger(__name__)


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)
    for d in ('DATASET_DIR', 'MODELS_DIR', 'REPORTS_DIR', 'UPLOAD_DIR', 'RECORDINGS_DIR', 'LOG_DIR', 'BACKUP_DIR'):
        app.config[d].mkdir(parents=True, exist_ok=True)
    from . import maintenance
    if not app.config.get('TESTING'):
        maintenance.setup_logging(app)

    from . import db, security
    db.init_app(app)
    security.init_app(app)

    from . import (activity, assignments, auth, calendar_, chat, control, insights, main, meetings, recordings, shell,
                   student, teams)
    for mod in (main, auth, shell, teams, assignments, chat, calendar_, meetings, insights, student, control, recordings, activity):
        app.register_blueprint(mod.bp)

    from . import realtime, vision
    socketio.init_app(app)                # same-origin Socket.IO only
    realtime.init(app)
    try:
        with app.app_context():
            from . import migrate
            migrate.run()
            n = vision.load_gallery()
            log.info('Loaded face profiles for %d students', n)
    except Exception as exc:  # noqa: BLE001 — DB may be offline at start; run.py reports it
        log.warning('Could not load face profiles yet: %s', exc)

    maintenance.start(app)

    # Behind Cloudflare Tunnel / ngrok: trust X-Forwarded-Proto/Host so links and the
    # Socket.IO origin check use the public https:// address. Applied last so it wraps everything.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    lk = urlparse(app.config['LIVEKIT_URL']) if app.config['LIVEKIT_URL'] else None
    lk_hosts = f" wss://{lk.hostname} https://{lk.hostname}" if lk and lk.hostname else ''

    @app.errorhandler(404)
    def not_found(_e):
        return render_template('error.html', code=404, message='That page does not exist or you do not have access to it.'), 404

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template('error.html', code=403, message='Only the classroom owner can do that.'), 403

    @app.errorhandler(500)
    def server_error(_e):
        # The full error is already written to logs/errors.log by Flask's logger.
        from datetime import datetime
        msg = ('Something went wrong on the server, so this page could not be shown. '
               f'The details were saved in logs/errors.log at {datetime.now():%H:%M:%S}. '
               'Go back and try again; if it keeps happening, send the last lines of that file.')
        from flask import jsonify, request
        if request.path.startswith('/api/') or 'application/json' in (request.headers.get('Accept') or ''):
            return jsonify(ok=False, error='Something went wrong on the server. Please try again.'), 500
        try:
            return render_template('error.html', code=500, message=msg), 500
        except Exception:  # noqa: BLE001 — never fail while reporting a failure
            return msg, 500

    @app.errorhandler(413)
    def too_large(_e):
        return render_template('error.html', code=413, message='That upload is too large.'), 413

    @app.template_filter('initials')
    def initials(name):
        parts = [p for p in (name or '?').split() if p]
        return ''.join(p[0] for p in parts[:2]).upper() or '?'

    @app.template_filter('ago')
    def ago(dt):
        from datetime import datetime
        if not dt:
            return ''
        s = int((datetime.now() - dt).total_seconds())
        if s < 60:
            return 'just now'
        if s < 3600:
            return f'{s // 60} min ago'
        if s < 86400:
            return f'{s // 3600} h ago'
        if s < 7 * 86400:
            return dt.strftime('%a %H:%M')
        return dt.strftime('%d %b %Y')

    @app.after_request
    def headers(resp):
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        resp.headers.setdefault('X-Frame-Options', 'DENY')
        resp.headers.setdefault('Referrer-Policy', 'same-origin')
        resp.headers.setdefault('Permissions-Policy', 'camera=(self), microphone=(self), display-capture=(self), geolocation=()')
        resp.headers.setdefault(
            'Content-Security-Policy',
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self'; "
            f"script-src 'self'; worker-src 'self' blob:; connect-src 'self' ws: wss:{lk_hosts}; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        return resp

    return app
