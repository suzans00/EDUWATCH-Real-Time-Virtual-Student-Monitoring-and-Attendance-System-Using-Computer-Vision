"""Landing page, health check and shareable join links."""
import io

from flask import Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for

from . import db, netinfo
from .security import login_required

bp = Blueprint('main', __name__)


@bp.get('/')
def index():
    if session.get('role'):
        return redirect(url_for('shell.activity'))
    return render_template('index.html')


@bp.get('/health')
def health():
    try:
        db.check()
        return jsonify(status='ok', database='connected')
    except Exception:  # noqa: BLE001 — details go to the log, never to the page (they can name the DB user and host)
        current_app.logger.exception('health check: database not reachable')
        return jsonify(status='error', database='not reachable'), 503


@bp.get('/about')
def about():
    """Old address of the description page; the front page now has it all."""
    return redirect(url_for('main.index'), code=301)


@bp.get('/join')
def join_form():
    """The class-code box on the front page: /join?code=EW-7K2QF."""
    code = ''.join(ch for ch in (request.args.get('code') or '').strip().upper() if ch.isalnum() or ch == '-')[:16]
    if not code:
        flash('Type the class code your teacher gave you, for example EW-7K2QF.', 'error')
        return redirect(url_for('main.index'))
    return redirect(url_for('main.join_link', code=code))


@bp.get('/join/<code>')
def join_link(code):
    """https://<your-link>/join/EW-7K2QF — joins the team (students) and opens its live meeting if any."""
    code = code.strip().upper()[:16]
    if not session.get('role'):
        return redirect(url_for('auth.login', next=url_for('main.join_link', code=code)))
    return redirect(url_for('teams.join_code', code=code))


@bp.get('/favicon.ico')
def favicon():
    return redirect(url_for('static', filename='img/favicon.svg'), code=301)


@bp.app_context_processor
def links():
    return {'public_url': netinfo.public_url}


@bp.get('/share')
@login_required
def share():
    """How others reach this EDUWatch: addresses, QR codes, router and firewall steps."""
    cfg = current_app.config
    urls = netinfo.base_urls()
    using_localhost = (request.host or '').split(':')[0] in ('localhost', '127.0.0.1')
    return render_template('shell/share.html', urls=urls, public=cfg['PUBLIC_URL'], https_port=cfg['HTTPS_PORT'],
                           http_port=cfg['PORT'], https=cfg['HTTPS_ENABLED'], using_localhost=using_localhost,
                           lan_ips=netinfo.lan_ips())


@bp.get('/qr.svg')
@login_required
def qr():
    import qrcode
    import qrcode.image.svg
    data = request.args.get('u', '')[:300]
    if not data.startswith(('https://', 'http://')):
        abort(400)
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), mimetype='image/svg+xml', headers={'Cache-Control': 'private, max-age=3600'})
