"""
Start EDUWatch:   python run.py      (or double-click run.bat on Windows)

  This computer:          http://localhost:5000
  Everyone else:          https://<this computer's IP>:5443   (Wi-Fi/LAN, or the internet with port forwarding)
"""
import sys
import threading

from werkzeug.serving import make_server

from app import create_app, db, netinfo, socketio

app = create_app()


def start_https(cfg):
    """Second listener with TLS so phones/laptops elsewhere can use the camera (browsers require https)."""
    if cfg['CERT_FILE'] and cfg['KEY_FILE']:
        cert, key = cfg['CERT_FILE'], cfg['KEY_FILE']
    else:
        cert, key = netinfo.ensure_certificate(cfg['CERT_DIR'], [netinfo.host_of(cfg['PUBLIC_URL'])])
    server = make_server(cfg['HOST'], cfg['HTTPS_PORT'], app, threaded=True, ssl_context=(str(cert), str(key)))
    threading.Thread(target=server.serve_forever, name='https', daemon=True).start()
    return server


if __name__ == '__main__':
    cfg = app.config
    try:
        with app.app_context():
            db.check()
            db.one('SELECT 1 FROM sessions LIMIT 1')
    except Exception as exc:  # noqa: BLE001
        print('\n  Cannot use the MySQL database:', exc)
        print('  1. Open the XAMPP Control Panel and click Start next to MySQL.')
        print('  2. In phpMyAdmin (http://localhost/phpmyadmin) import database/eduwatch.sql.')
        print(f"  3. Check DB_USER / DB_PASSWORD / DB_NAME in .env (now {cfg['DB_USER']}@{cfg['DB_HOST']}:{cfg['DB_PORT']}/{cfg['DB_NAME']}).\n")
        sys.exit(1)

    lines = [f"  On this computer:      http://localhost:{cfg['PORT']}"]
    if cfg['HTTPS_ENABLED']:
        try:
            start_https(cfg)
            with app.app_context():
                for u in netinfo.base_urls(cfg):
                    lines.append(f"  Students / other devices: {u}")
        except OSError as exc:
            lines.append(f"  (HTTPS on port {cfg['HTTPS_PORT']} could not start: {exc})")
    print('\n  EDUWatch is running\n' + '\n'.join(lines) +
          '\n  The first time, browsers warn about the certificate: choose Advanced -> Proceed.'
          '\n  Press Ctrl+C to stop.\n')
    socketio.run(app, host=cfg['HOST'], port=cfg['PORT'], allow_unsafe_werkzeug=True)
