"""
Automatic, safe database upgrade at start-up.

If you imported an older eduwatch.sql, EDUWatch adds the newer tables and columns
here — nothing is deleted, your accounts and data stay. Works on XAMPP MariaDB and MySQL 8.
"""
import logging

from . import db

log = logging.getLogger(__name__)

TABLES = {
    'whiteboards': """
        CREATE TABLE IF NOT EXISTS whiteboards (
          board_id        INT UNSIGNED  NOT NULL AUTO_INCREMENT,
          team_id         INT UNSIGNED  NOT NULL,
          session_id      INT UNSIGNED  NULL,
          created_by      INT UNSIGNED  NOT NULL,
          title           VARCHAR(200)  NOT NULL,
          data            LONGTEXT      NULL COMMENT 'JSON list of drawing operations',
          created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (board_id),
          UNIQUE KEY uq_board_session (session_id),
          KEY idx_board_team (team_id),
          CONSTRAINT fk_board_team    FOREIGN KEY (team_id)    REFERENCES teams (team_id)       ON DELETE CASCADE,
          CONSTRAINT fk_board_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE SET NULL,
          CONSTRAINT fk_board_user    FOREIGN KEY (created_by) REFERENCES users (user_id)       ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'polls': """
        CREATE TABLE IF NOT EXISTS polls (
          poll_id         INT UNSIGNED  NOT NULL AUTO_INCREMENT,
          session_id      INT UNSIGNED  NOT NULL,
          created_by      INT UNSIGNED  NOT NULL,
          question        VARCHAR(300)  NOT NULL,
          options         TEXT          NOT NULL COMMENT 'JSON list of option texts',
          correct_index   TINYINT       NULL COMMENT 'optional right answer (quiz)',
          is_open         TINYINT(1)    NOT NULL DEFAULT 1,
          created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          closed_at       DATETIME      NULL,
          PRIMARY KEY (poll_id),
          KEY idx_poll_session (session_id),
          CONSTRAINT fk_poll_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
          CONSTRAINT fk_poll_user    FOREIGN KEY (created_by) REFERENCES users (user_id)       ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'poll_votes': """
        CREATE TABLE IF NOT EXISTS poll_votes (
          poll_id         INT UNSIGNED  NOT NULL,
          user_id         INT UNSIGNED  NOT NULL,
          option_index    TINYINT UNSIGNED NOT NULL,
          voted_at        DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (poll_id, user_id),
          CONSTRAINT fk_vote_poll FOREIGN KEY (poll_id) REFERENCES polls (poll_id) ON DELETE CASCADE,
          CONSTRAINT fk_vote_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'team_settings': """
        CREATE TABLE IF NOT EXISTS team_settings (
          team_id                  INT UNSIGNED  NOT NULL,
          monitoring_enabled       TINYINT(1)    NOT NULL DEFAULT 1,
          monitor_only_scheduled   TINYINT(1)    NOT NULL DEFAULT 0 COMMENT 'analyse only during the weekly schedule',
          yolo_enabled             TINYINT(1)    NOT NULL DEFAULT 1,
          yolo_confidence          DECIMAL(3,2)  NOT NULL DEFAULT 0.45,
          phone_confidence         DECIMAL(3,2)  NOT NULL DEFAULT 0.35,
          allow_student_cam        TINYINT(1)    NOT NULL DEFAULT 1,
          allow_student_mic        TINYINT(1)    NOT NULL DEFAULT 1,
          audio_analysis           TINYINT(1)    NOT NULL DEFAULT 1,
          audio_sensitivity        TINYINT       NOT NULL DEFAULT 5 COMMENT '1 (only loud sound) .. 10 (very sensitive)',
          analyze_teacher_audio    TINYINT(1)    NOT NULL DEFAULT 1,
          analyze_student_audio    TINYINT(1)    NOT NULL DEFAULT 1,
          detect_noise             TINYINT(1)    NOT NULL DEFAULT 1,
          recording_retention_days SMALLINT      NOT NULL DEFAULT 30,
          base_attentive_pct       DECIMAL(5,2)  NOT NULL DEFAULT 80.00,
          base_teacher_talk_pct    DECIMAL(5,2)  NOT NULL DEFAULT 60.00,
          base_student_talk_pct    DECIMAL(5,2)  NOT NULL DEFAULT 20.00,
          base_participation_hour  DECIMAL(6,2)  NOT NULL DEFAULT 4.00 COMMENT 'participation events per student per hour',
          base_distraction_hour    DECIMAL(6,2)  NOT NULL DEFAULT 6.00 COMMENT 'acceptable distraction events per student per hour',
          w_attention              TINYINT       NOT NULL DEFAULT 40,
          w_participation          TINYINT       NOT NULL DEFAULT 25,
          w_speaking               TINYINT       NOT NULL DEFAULT 15,
          w_distraction            TINYINT       NOT NULL DEFAULT 20,
          updated_at               DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (team_id),
          CONSTRAINT fk_tset_team FOREIGN KEY (team_id) REFERENCES teams (team_id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'activity_events': """
        CREATE TABLE IF NOT EXISTS activity_events (
          event_id        BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          session_id      INT UNSIGNED  NOT NULL,
          user_id         INT UNSIGNED  NULL,
          type            VARCHAR(30)   NOT NULL COMMENT 'hand, reaction, chat, poll_vote, screen_share, object, movement, noise, silence',
          detail          VARCHAR(255)  NULL,
          confidence      DECIMAL(4,3)  NULL,
          created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (event_id),
          KEY idx_event_session (session_id, user_id, type),
          KEY idx_event_time (session_id, created_at),
          CONSTRAINT fk_event_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
          CONSTRAINT fk_event_user    FOREIGN KEY (user_id)    REFERENCES users (user_id)       ON DELETE SET NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'audio_stats': """
        CREATE TABLE IF NOT EXISTS audio_stats (
          stat_id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          session_id       INT UNSIGNED  NOT NULL,
          user_id          INT UNSIGNED  NULL,
          source           ENUM('instructor','student','room') NOT NULL,
          speech_seconds   DECIMAL(7,2)  NOT NULL DEFAULT 0,
          noise_seconds    DECIMAL(7,2)  NOT NULL DEFAULT 0,
          silence_seconds  DECIMAL(7,2)  NOT NULL DEFAULT 0,
          loud_seconds     DECIMAL(7,2)  NOT NULL DEFAULT 0,
          muted_seconds    DECIMAL(7,2)  NOT NULL DEFAULT 0,
          student_speech_seconds DECIMAL(7,2) NULL COMMENT 'room microphone: speech while the instructor was not speaking',
          avg_db           DECIMAL(5,1)  NULL,
          peak_db          DECIMAL(5,1)  NULL,
          window_seconds   DECIMAL(6,2)  NOT NULL,
          created_at       DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (stat_id),
          KEY idx_audio_session (session_id, source, created_at),
          KEY idx_audio_user (user_id, created_at),
          CONSTRAINT fk_audio_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
          CONSTRAINT fk_audio_user    FOREIGN KEY (user_id)    REFERENCES users (user_id)       ON DELETE SET NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'room_summaries': """
        CREATE TABLE IF NOT EXISTS room_summaries (
          summary_id      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          session_id      INT UNSIGNED  NOT NULL,
          detected        SMALLINT UNSIGNED NOT NULL DEFAULT 0,
          attentive       SMALLINT UNSIGNED NOT NULL DEFAULT 0,
          distracted      SMALLINT UNSIGNED NOT NULL DEFAULT 0,
          unknown         SMALLINT UNSIGNED NOT NULL DEFAULT 0,
          confidence      DECIMAL(4,3)  NULL,
          objects         VARCHAR(255)  NULL,
          created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (summary_id),
          KEY idx_room_session (session_id, created_at),
          CONSTRAINT fk_room_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'room_observations': """
        CREATE TABLE IF NOT EXISTS room_observations (
          obs_id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          session_id      INT UNSIGNED  NOT NULL,
          track_id        INT UNSIGNED  NOT NULL,
          student_id      INT UNSIGNED  NULL,
          state           ENUM('attentive','distracted','unknown') NOT NULL,
          confidence      DECIMAL(4,3)  NULL,
          movement        DECIMAL(6,2)  NULL,
          high_movement   TINYINT(1)    NOT NULL DEFAULT 0,
          phone           TINYINT(1)    NOT NULL DEFAULT 0,
          created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (obs_id),
          KEY idx_robs_session (session_id, track_id, created_at),
          KEY idx_robs_student (student_id, created_at),
          CONSTRAINT fk_robs_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
          CONSTRAINT fk_robs_student FOREIGN KEY (student_id) REFERENCES students (student_id) ON DELETE SET NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'recordings': """
        CREATE TABLE IF NOT EXISTS recordings (
          recording_id     INT UNSIGNED  NOT NULL AUTO_INCREMENT,
          session_id       INT UNSIGNED  NOT NULL,
          team_id          INT UNSIGNED  NOT NULL,
          started_by       INT UNSIGNED  NULL,
          title            VARCHAR(200)  NOT NULL,
          file_name        VARCHAR(255)  NOT NULL,
          mime             VARCHAR(80)   NOT NULL DEFAULT 'video/webm',
          status           ENUM('recording','paused','completed','interrupted','failed','deleted') NOT NULL DEFAULT 'recording',
          size_bytes       BIGINT UNSIGNED NOT NULL DEFAULT 0,
          duration_seconds INT UNSIGNED  NOT NULL DEFAULT 0,
          chunks           INT UNSIGNED  NOT NULL DEFAULT 0,
          includes_audio   TINYINT(1)    NOT NULL DEFAULT 1,
          shared_with_team TINYINT(1)    NOT NULL DEFAULT 0,
          error            VARCHAR(255)  NULL,
          started_at       DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          last_chunk_at    DATETIME      NULL,
          ended_at         DATETIME      NULL,
          retention_until  DATE          NULL,
          PRIMARY KEY (recording_id),
          KEY idx_rec_team (team_id, started_at),
          KEY idx_rec_session (session_id),
          KEY idx_rec_status (status, retention_until),
          CONSTRAINT fk_rec_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
          CONSTRAINT fk_rec_team    FOREIGN KEY (team_id)    REFERENCES teams (team_id)       ON DELETE CASCADE,
          CONSTRAINT fk_rec_user    FOREIGN KEY (started_by) REFERENCES users (user_id)       ON DELETE SET NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'audit_log': """
        CREATE TABLE IF NOT EXISTS audit_log (
          audit_id        BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          user_id         INT UNSIGNED  NULL,
          action          VARCHAR(60)   NOT NULL,
          target_type     VARCHAR(30)   NULL,
          target_id       INT UNSIGNED  NULL,
          detail          TEXT          NULL,
          ip_address      VARCHAR(45)   NULL,
          created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (audit_id),
          KEY idx_audit_user (user_id, created_at),
          KEY idx_audit_target (target_type, target_id),
          CONSTRAINT fk_audit_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE SET NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'camera_permission_requests': """
        CREATE TABLE IF NOT EXISTS camera_permission_requests (
          request_id      INT UNSIGNED  NOT NULL AUTO_INCREMENT,
          session_id      INT UNSIGNED  NOT NULL,
          team_id         INT UNSIGNED  NOT NULL COMMENT 'the classroom',
          student_id      INT UNSIGNED  NOT NULL,
          teacher_id      INT UNSIGNED  NULL COMMENT 'who decided',
          request_type    ENUM('camera_off','camera_on','teacher_request') NOT NULL,
          reason          VARCHAR(300)  NULL,
          status          ENUM('pending','approved','rejected','revoked','cancelled','sent') NOT NULL DEFAULT 'pending',
          requested_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          reviewed_at     DATETIME      NULL,
          PRIMARY KEY (request_id),
          KEY idx_camreq_session (session_id, status),
          KEY idx_camreq_student (student_id, requested_at),
          CONSTRAINT fk_camreq_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
          CONSTRAINT fk_camreq_team    FOREIGN KEY (team_id)    REFERENCES teams (team_id)       ON DELETE CASCADE,
          CONSTRAINT fk_camreq_student FOREIGN KEY (student_id) REFERENCES students (student_id) ON DELETE CASCADE,
          CONSTRAINT fk_camreq_teacher FOREIGN KEY (teacher_id) REFERENCES users (user_id)       ON DELETE SET NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    'camera_status_logs': """
        CREATE TABLE IF NOT EXISTS camera_status_logs (
          log_id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          session_id      INT UNSIGNED  NOT NULL,
          team_id         INT UNSIGNED  NOT NULL COMMENT 'the classroom',
          student_id      INT UNSIGNED  NOT NULL,
          camera_status   ENUM('active','off_granted','off_teacher','disconnected','denied','requested','reconnect_required','network_disconnected') NOT NULL,
          started_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
          ended_at        DATETIME      NULL,
          duration_seconds INT UNSIGNED NULL,
          PRIMARY KEY (log_id),
          KEY idx_camlog_session_student (session_id, student_id, started_at),
          KEY idx_camlog_open (session_id, ended_at),
          CONSTRAINT fk_camlog_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
          CONSTRAINT fk_camlog_team    FOREIGN KEY (team_id)    REFERENCES teams (team_id)       ON DELETE CASCADE,
          CONSTRAINT fk_camlog_student FOREIGN KEY (student_id) REFERENCES students (student_id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
}

COLUMNS = [
    ('sessions', 'allow_student_share', "TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'students may share their screen'"),
    ('sessions', 'allow_student_draw', "TINYINT(1) NOT NULL DEFAULT 0 COMMENT 'students may draw on the whiteboard'"),
    ('sessions', 'nudges', "TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'remind distracted/sleeping students'"),
    ('meeting_messages', 'file_id', "INT UNSIGNED NULL COMMENT 'file shared in the meeting chat'"),
    ('messages', 'file_id', "INT UNSIGNED NULL COMMENT 'file shared in private chat'"),
    ('sessions', 'monitoring_enabled', "TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'engagement analysis running'"),
    ('sessions', 'allow_student_cam', "TINYINT(1) NOT NULL DEFAULT 1"),
    ('sessions', 'allow_student_mic', "TINYINT(1) NOT NULL DEFAULT 1"),
    ('sessions', 'audio_analysis', "TINYINT(1) NOT NULL DEFAULT 1"),
    ('engagement_records', 'movement', "DECIMAL(6,2) NULL COMMENT 'average face movement, % of frame width per frame'"),
    ('engagement_records', 'confidence', "DECIMAL(4,3) NULL COMMENT 'share of frames supporting the decision'"),
    ('engagement_records', 'source', "ENUM('device','room') NOT NULL DEFAULT 'device'"),
    ('team_settings', 'phone_confidence', "DECIMAL(3,2) NOT NULL DEFAULT 0.35 COMMENT 'phones are small: own threshold'"),
    ('sessions', 'allow_student_record', "TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'students may record the class for themselves'"),
    ('attendance', 'approved_off_seconds', "INT UNSIGNED NOT NULL DEFAULT 0 COMMENT 'camera off with the teacher’s permission (not verified presence)'"),
    ('attendance', 'unavailable_seconds', "INT UNSIGNED NOT NULL DEFAULT 0 COMMENT 'camera unavailable: disconnected, denied or off without permission'"),
    ('attendance', 'disconnected_seconds', "INT UNSIGNED NOT NULL DEFAULT 0 COMMENT 'network connection lost during the class'"),
    ('sessions', 'students_see_each_other', "TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'students receive each other camera and sound'"),
]

INDEXES = [
    ('engagement_records', 'idx_engagement_student_time', '(student_id, `timestamp`)'),
    ('engagement_records', 'idx_engagement_session_time', '(session_id, `timestamp`)'),
    ('alerts', 'idx_alert_session_student', '(session_id, student_id, type)'),
    ('meeting_messages', 'idx_mm_user', '(session_id, user_id)'),
]

ALERT_TYPES = ('sleeping', 'distracted', 'absent', 'phone_detected', 'multiple_faces', 'unknown_face', 'left_class',
               'camera_unavailable', 'camera_request')

REPORT_TYPES = ('attendance_csv', 'engagement_csv', 'session_pdf', 'accuracy_csv', 'register_csv',
                'student_pdf', 'teacher_pdf', 'classroom_pdf', 'activity_csv')


def run():
    for name, ddl in TABLES.items():
        db.execute(ddl)
    for table, column, ddl in COLUMNS:
        exists = db.one("""SELECT 1 FROM information_schema.COLUMNS
                           WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s""", (table, column))
        if not exists:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}')
            log.info('Database upgraded: %s.%s added', table, column)
    for table, name, cols in INDEXES:
        exists = db.one("""SELECT 1 FROM information_schema.STATISTICS
                           WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s LIMIT 1""", (table, name))
        if not exists:
            db.execute(f'ALTER TABLE {table} ADD INDEX {name} {cols}')
            log.info('Database upgraded: index %s on %s', name, table)
    # widen the alerts.type list for camera events (adding ENUM values keeps every existing row)
    row = db.one("""SELECT COLUMN_TYPE AS t FROM information_schema.COLUMNS
                     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'alerts' AND COLUMN_NAME = 'type'""")
    if row and any(f"'{v}'" not in row['t'] for v in ALERT_TYPES):
        values = ','.join(f"'{v}'" for v in ALERT_TYPES)
        db.execute(f'ALTER TABLE alerts MODIFY COLUMN type ENUM({values}) NOT NULL')
        log.info('Database upgraded: alerts.type values added')
    # widen the reports.type list (adding values to an ENUM keeps every existing row)
    row = db.one("""SELECT COLUMN_TYPE AS t FROM information_schema.COLUMNS
                     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'reports' AND COLUMN_NAME = 'type'""")
    if row and any(f"'{v}'" not in row['t'] for v in REPORT_TYPES):
        values = ','.join(f"'{v}'" for v in REPORT_TYPES)
        db.execute(f'ALTER TABLE reports MODIFY COLUMN type ENUM({values}) NOT NULL')
        log.info('Database upgraded: reports.type values added')
