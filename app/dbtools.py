"""
Database health check, safe clean-up and backups.

    python manage.py db-check      report problems (changes nothing)
    python manage.py db-fix        back up first, then fix what can be fixed safely
    python manage.py backup        full SQL backup into BACKUP_DIR (import it in phpMyAdmin to restore)

Checks: missing tables/indexes, non-InnoDB tables, accounts without their student/instructor row,
duplicate e-mail addresses, exact duplicate alerts and engagement records, meetings stuck 'live',
chat messages pointing at deleted files, files/recordings missing on disk, impossible attendance values,
attendance of students no longer in the team.
Existing data is preserved: the fixer only deletes exact duplicates, clears broken file links,
ends stale meetings and recomputes attendance — after a full backup.
"""
from datetime import datetime
from pathlib import Path

from flask import current_app

from . import db, migrate


def _count(sql, args=None):
    return int(db.one(sql, args)['n'])


def check():
    """List of {'key', 'title', 'count', 'fixable', 'detail'}."""
    out = []

    def add(key, title, count, fixable=False, detail=None):
        out.append({'key': key, 'title': title, 'count': int(count), 'fixable': fixable, 'detail': detail or ''})

    tables = {r['t'] for r in db.query("SELECT TABLE_NAME AS t FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()")}
    missing = [t for t in migrate.TABLES if t not in tables]
    add('missing_tables', 'Tables missing (created automatically when EDUWatch starts)', len(missing), True, ', '.join(missing))
    idx = []
    for table, name, _cols in migrate.INDEXES:
        if not db.one("""SELECT 1 FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
                         AND INDEX_NAME = %s LIMIT 1""", (table, name)):
            idx.append(f'{table}.{name}')
    add('missing_indexes', 'Performance indexes missing', len(idx), True, ', '.join(idx))
    engines = db.query("""SELECT TABLE_NAME AS t, ENGINE AS e FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()
                          AND TABLE_TYPE = 'BASE TABLE' AND ENGINE <> 'InnoDB'""")
    add('non_innodb', 'Tables not using InnoDB (foreign keys not enforced)', len(engines), False,
        ', '.join(f"{r['t']} ({r['e']})" for r in engines))
    add('student_no_profile', 'Student accounts without a student profile row',
        _count("SELECT COUNT(*) n FROM users u LEFT JOIN students s ON s.student_id = u.user_id WHERE u.role = 'student' AND s.student_id IS NULL"))
    add('instructor_no_profile', 'Instructor accounts without an instructor row',
        _count("SELECT COUNT(*) n FROM users u LEFT JOIN instructors i ON i.instructor_id = u.user_id WHERE u.role = 'instructor' AND i.instructor_id IS NULL"),
        True)
    dup = db.query('SELECT LOWER(email) AS e, COUNT(*) AS c FROM users GROUP BY LOWER(email) HAVING COUNT(*) > 1')
    add('duplicate_emails', 'E-mail addresses used by more than one account (ignoring case)', len(dup), False,
        ', '.join(r['e'] for r in dup[:20]))
    add('duplicate_alerts', 'Exact duplicate alerts', _count("""
        SELECT COALESCE(SUM(c - 1), 0) n FROM (SELECT COUNT(*) c FROM alerts GROUP BY session_id, student_id, type, message, created_at
        HAVING COUNT(*) > 1) x"""), True)
    add('duplicate_engagement', 'Exact duplicate engagement records', _count("""
        SELECT COALESCE(SUM(c - 1), 0) n FROM (SELECT COUNT(*) c FROM engagement_records GROUP BY session_id, student_id, `timestamp`, status, source
        HAVING COUNT(*) > 1) x"""), True)
    add('stale_live', 'Meetings still "live" after 12 hours (server stopped during class)',
        _count("SELECT COUNT(*) n FROM sessions WHERE status = 'live' AND COALESCE(start_time, created_at) < NOW() - INTERVAL 12 HOUR"), True)
    add('broken_chat_files', 'Chat messages linked to files that no longer exist', _count("""
        SELECT (SELECT COUNT(*) FROM meeting_messages m LEFT JOIN files f ON f.file_id = m.file_id WHERE m.file_id IS NOT NULL AND f.file_id IS NULL)
             + (SELECT COUNT(*) FROM messages m LEFT JOIN files f ON f.file_id = m.file_id WHERE m.file_id IS NOT NULL AND f.file_id IS NULL) AS n"""), True)
    up = Path(current_app.config['UPLOAD_DIR'])
    lost = [f['original_name'] for f in db.query('SELECT stored_name, original_name FROM files') if not (up / f['stored_name']).exists()]
    add('files_missing', 'Uploaded files missing on disk', len(lost), False, ', '.join(lost[:20]))
    rec_dir = Path(current_app.config['RECORDINGS_DIR'])
    lost_rec = [r for r in db.query("SELECT recording_id, file_name FROM recordings WHERE status NOT IN ('deleted','recording','paused')")
                if r['file_name'] and not (rec_dir / r['file_name']).exists()]
    add('recordings_missing', 'Recordings whose video file is missing', len(lost_rec), True,
        ', '.join(str(r['recording_id']) for r in lost_rec[:20]))
    add('bad_attendance', 'Attendance rows with impossible values (over 100 % or negative)',
        _count('SELECT COUNT(*) n FROM attendance WHERE attendance_percentage > 100 OR attendance_percentage < 0 OR present_seconds < 0'), True)
    add('attendance_not_member', 'Attendance of students no longer in the classroom (kept as history)', _count("""
        SELECT COUNT(*) n FROM attendance a JOIN sessions s ON s.session_id = a.session_id
        LEFT JOIN team_members tm ON tm.team_id = s.team_id AND tm.user_id = a.student_id WHERE tm.user_id IS NULL"""))
    add('null_scores', 'Engagement records without an attention score',
        _count('SELECT COUNT(*) n FROM engagement_records WHERE attention_score IS NULL'))
    return out


def backup(label='backup'):
    """Write a complete SQL dump (structure + data) that phpMyAdmin or `mysql` can import."""
    out_dir = Path(current_app.config['BACKUP_DIR'])
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"eduwatch-{label}-{datetime.now():%Y%m%d-%H%M%S}.sql"
    conn = db._conn()
    tables = [r['t'] for r in db.query("""SELECT TABLE_NAME AS t FROM information_schema.TABLES
                                          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE' ORDER BY TABLE_NAME""")]
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(f'-- EDUWatch backup {datetime.now():%Y-%m-%d %H:%M:%S}\nSET NAMES utf8mb4;\nSET FOREIGN_KEY_CHECKS = 0;\n\n')
        for t in tables:
            create = db.one(f'SHOW CREATE TABLE `{t}`')
            fh.write(f'DROP TABLE IF EXISTS `{t}`;\n{create["Create Table"]};\n\n')
            offset = 0
            while True:
                rows = db.query(f'SELECT * FROM `{t}` LIMIT 500 OFFSET {offset}')
                if not rows:
                    break
                cols = ', '.join(f'`{c}`' for c in rows[0])
                values = ',\n'.join('(' + ', '.join(_literal(conn, v) for v in r.values()) + ')' for r in rows)
                fh.write(f'INSERT INTO `{t}` ({cols}) VALUES\n{values};\n')
                offset += 500
            fh.write('\n')
        fh.write('SET FOREIGN_KEY_CHECKS = 1;\n')
    return path


def _literal(conn, v):
    if v is None:
        return 'NULL'
    if isinstance(v, (bytes, bytearray)):
        return '0x' + v.hex() if v else "''"
    return conn.literal(v)


def fix():
    """Back up, then apply the safe fixes. Returns (backup path, list of 'what was done')."""
    from . import services
    path = backup('before-fix')
    done = []
    migrate.run()
    done.append('Created missing tables, columns and indexes')
    n = db.execute("""INSERT INTO instructors (instructor_id) SELECT u.user_id FROM users u LEFT JOIN instructors i
                      ON i.instructor_id = u.user_id WHERE u.role = 'instructor' AND i.instructor_id IS NULL""")
    done.append('Added missing instructor rows')
    n = db.run("""DELETE a FROM alerts a JOIN alerts b ON a.session_id = b.session_id AND a.student_id = b.student_id AND a.type = b.type
                  AND a.message = b.message AND a.created_at = b.created_at AND a.alert_id > b.alert_id""")
    done.append(f'Removed {n} duplicate alert(s)')
    n = db.run("""DELETE e FROM engagement_records e JOIN engagement_records f ON e.session_id = f.session_id AND e.student_id = f.student_id
                  AND e.`timestamp` = f.`timestamp` AND e.status = f.status AND e.source = f.source AND e.record_id > f.record_id""")
    done.append(f'Removed {n} duplicate engagement record(s)')
    stale = db.query("SELECT session_id FROM sessions WHERE status = 'live' AND COALESCE(start_time, created_at) < NOW() - INTERVAL 12 HOUR")
    for s in stale:
        last = db.one('SELECT MAX(`timestamp`) t FROM engagement_records WHERE session_id = %s', (s['session_id'],))['t']
        services.end_session(s['session_id'])
        if last:
            db.execute('UPDATE sessions SET end_time = %s WHERE session_id = %s', (last, s['session_id']))
    done.append(f'Ended {len(stale)} stale live meeting(s)')
    a = db.run('UPDATE meeting_messages m LEFT JOIN files f ON f.file_id = m.file_id SET m.file_id = NULL WHERE m.file_id IS NOT NULL AND f.file_id IS NULL')
    b = db.run('UPDATE messages m LEFT JOIN files f ON f.file_id = m.file_id SET m.file_id = NULL WHERE m.file_id IS NOT NULL AND f.file_id IS NULL')
    done.append(f'Cleared {a + b} broken chat file link(s)')
    rec_dir = Path(current_app.config['RECORDINGS_DIR'])
    k = 0
    for r in db.query("SELECT recording_id, file_name FROM recordings WHERE status NOT IN ('deleted','recording','paused')"):
        if r['file_name'] and not (rec_dir / r['file_name']).exists():
            db.execute("UPDATE recordings SET status = 'failed', error = 'Video file missing on disk' WHERE recording_id = %s", (r['recording_id'],))
            k += 1
    done.append(f'Marked {k} recording(s) with missing files')
    bad = db.query('SELECT session_id, student_id FROM attendance WHERE attendance_percentage > 100 OR attendance_percentage < 0 OR present_seconds < 0')
    for r in bad:
        db.execute('UPDATE attendance SET present_seconds = GREATEST(present_seconds, 0) WHERE session_id = %s AND student_id = %s',
                   (r['session_id'], r['student_id']))
        services.recompute_attendance(r['session_id'], r['student_id'])
    done.append(f'Recomputed {len(bad)} attendance row(s)')
    return path, done
