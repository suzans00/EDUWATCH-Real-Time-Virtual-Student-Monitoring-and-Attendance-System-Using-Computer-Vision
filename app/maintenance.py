"""
Background housekeeping (runs in one daemon thread, so it never blocks web requests):
  • every minute: recordings that stopped uploading → 'interrupted'; expired recordings deleted
  • rotating log files in LOG_DIR (errors are also shown on the Control center status page)
"""
import logging
import threading
import time
from logging.handlers import RotatingFileHandler

log = logging.getLogger(__name__)
_started = False


def setup_logging(app):
    log_dir = app.config['LOG_DIR']
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return
    fmt = logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s')
    main = RotatingFileHandler(log_dir / 'eduwatch.log', maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8')
    main.setLevel(logging.INFO)
    main.setFormatter(fmt)
    errors = RotatingFileHandler(log_dir / 'errors.log', maxBytes=2 * 1024 * 1024, backupCount=5, encoding='utf-8')
    errors.setLevel(logging.WARNING)
    errors.setFormatter(fmt)
    root.addHandler(main)
    root.addHandler(errors)
    if root.level > logging.INFO or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)


def recent_errors(app, limit=30):
    path = app.config['LOG_DIR'] / 'errors.log'
    if not path.exists():
        return []
    with open(path, encoding='utf-8', errors='replace') as fh:
        lines = fh.readlines()[-400:]
    entries, cur = [], None
    for line in lines:
        if line[:4].isdigit() and ' ' in line[:30]:
            if cur:
                entries.append(cur)
            cur = line.rstrip()
        elif cur is not None:
            cur += '\n' + line.rstrip()
    if cur:
        entries.append(cur)
    return entries[-limit:][::-1]


def run_once(app):
    from . import recordings
    with app.app_context():
        return recordings.maintain()


def start(app):
    global _started
    if _started or app.config.get('TESTING'):
        return
    _started = True

    def loop():
        while True:
            time.sleep(60)
            try:
                run_once(app)
            except Exception:  # noqa: BLE001 — keep the housekeeping thread alive
                log.exception('maintenance run failed')

    threading.Thread(target=loop, name='maintenance', daemon=True).start()
