"""
MySQL access with PyMySQL (works with XAMPP's MariaDB and with MySQL 8).
One connection per thread, re-used and pinged; autocommit on.

    rows = query('SELECT * FROM users WHERE user_id = %s', (uid,))
    row  = one('SELECT ...', args)
    new_id = execute('INSERT ...', args)        # returns lastrowid
"""
import logging
import threading
import time

import pymysql

_local = threading.local()
_settings = {}
log_ = logging.getLogger(__name__)


def init_app(app):
    _settings.update(
        host=app.config['DB_HOST'], port=app.config['DB_PORT'], user=app.config['DB_USER'],
        password=app.config['DB_PASSWORD'], database=app.config['DB_NAME'],
    )


def _conn():
    c = getattr(_local, 'conn', None)
    if c is None:
        c = pymysql.connect(**_settings, charset='utf8mb4', autocommit=True,
                            cursorclass=pymysql.cursors.DictCursor, connect_timeout=5,
                            init_command=f"SET time_zone = '{_tz_offset()}'")
        _local.conn = c
    else:
        c.ping(reconnect=True)
    return c


def _tz_offset():
    """This computer's UTC offset, so MySQL NOW() matches Python's datetime.now() (e.g. +05:45 in Nepal)."""
    off = time.localtime().tm_gmtoff
    sign = '+' if off >= 0 else '-'
    off = abs(off)
    return f'{sign}{off // 3600:02d}:{off % 3600 // 60:02d}'


def query(sql, args=None):
    with _conn().cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def one(sql, args=None):
    rows = query(sql, args)
    return rows[0] if rows else None


def execute(sql, args=None):
    with _conn().cursor() as cur:
        cur.execute(sql, args)
        return cur.lastrowid


def in_list(values):
    """('%s,%s,%s', values) for an IN (...) clause."""
    values = list(values)
    return ','.join(['%s'] * len(values)) or 'NULL', values


def log(kind, description, user_id=None, session_id=None):
    """ActivityLog.logActivity()"""
    try:
        execute('INSERT INTO activity_logs (user_id, session_id, type, description) VALUES (%s,%s,%s,%s)',
                (user_id, session_id, kind[:40], description[:255]))
    except Exception as exc:  # logging must never break a request
        log_.warning('activity log failed: %s', exc)


def check():
    """Used by /health and at start-up to give a clear message if XAMPP's MySQL is off."""
    one('SELECT 1 AS ok')


def run(sql, args=None):
    """Execute and return the number of affected rows."""
    with _conn().cursor() as cur:
        return cur.execute(sql, args)
