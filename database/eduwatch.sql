-- =====================================================================
--  EDUWatch — Real-Time Virtual Student Monitoring and Attendance System
--  MySQL schema for XAMPP (MariaDB 10.4+) or MySQL 8.
--
--  Import in phpMyAdmin:  Import → choose this file → Import.
--
--  WARNING: this script DELETES the whole `eduwatch` database first and
--  recreates it empty. Do not import it again once you have real data.
-- =====================================================================

DROP DATABASE IF EXISTS eduwatch;
CREATE DATABASE eduwatch DEFAULT CHARACTER SET utf8mb4 DEFAULT COLLATE utf8mb4_unicode_ci;
USE eduwatch;
SET NAMES utf8mb4;

-- ---------------------------------------------------------------------
-- 1. Users (one login table; role = instructor or student)
-- ---------------------------------------------------------------------
CREATE TABLE users (
  user_id         INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  role            ENUM('instructor','student') NOT NULL,
  name            VARCHAR(120)  NOT NULL,
  email           VARCHAR(190)  NOT NULL,
  password_hash   VARCHAR(255)  NOT NULL,
  avatar_color    CHAR(7)       NOT NULL DEFAULT '#1d5fbf',
  about           VARCHAR(160)  NULL,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_login      DATETIME      NULL,
  last_seen       DATETIME      NULL,
  PRIMARY KEY (user_id),
  UNIQUE KEY uq_user_email (email),
  KEY idx_user_role (role)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 2. Instructor (class diagram: id, name, email, department)
-- ---------------------------------------------------------------------
CREATE TABLE instructors (
  instructor_id   INT UNSIGNED  NOT NULL,
  department      VARCHAR(120)  NULL,
  PRIMARY KEY (instructor_id),
  CONSTRAINT fk_instructor_user FOREIGN KEY (instructor_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 3. Student (class diagram: id, name, email, facialEmbedding)
--    facial_embedding = SFace 128-d vectors (float32, N x 128) from face
--    registration. LBPH (report baseline) keeps models/trainer.yml.
--    *_baseline = per-student calibration for fair attention scoring.
-- ---------------------------------------------------------------------
CREATE TABLE students (
  student_id         INT UNSIGNED  NOT NULL,
  roll_no            VARCHAR(40)   NOT NULL,
  face_registered    TINYINT(1)    NOT NULL DEFAULT 0,
  face_samples       SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  facial_embedding   LONGBLOB      NULL,
  embedding_count    SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  ear_baseline       DECIMAL(5,3)  NULL COMMENT 'eye aspect ratio with eyes open',
  yaw_baseline       DECIMAL(6,2)  NULL COMMENT 'head yaw when looking at the screen',
  pitch_baseline     DECIMAL(6,2)  NULL,
  gaze_baseline      DECIMAL(5,3)  NULL COMMENT 'horizontal iris offset when looking at the screen',
  face_registered_at DATETIME      NULL,
  PRIMARY KEY (student_id),
  UNIQUE KEY uq_student_roll (roll_no),
  CONSTRAINT fk_student_user FOREIGN KEY (student_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 4. Team = classroom: one subject, owned by an instructor, with a unique
--    room ID / join code (e.g. EW-7K2QF).
-- ---------------------------------------------------------------------
CREATE TABLE teams (
  team_id         INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  owner_id        INT UNSIGNED  NOT NULL,
  name            VARCHAR(150)  NOT NULL,
  description     VARCHAR(500)  NULL,
  code            VARCHAR(16)   NOT NULL COMMENT 'room ID students use to join',
  color           CHAR(7)       NOT NULL DEFAULT '#1d5fbf',
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (team_id),
  UNIQUE KEY uq_team_code (code),
  KEY idx_team_owner (owner_id),
  CONSTRAINT fk_team_owner FOREIGN KEY (owner_id) REFERENCES instructors (instructor_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE team_members (
  team_id         INT UNSIGNED  NOT NULL,
  user_id         INT UNSIGNED  NOT NULL,
  role            ENUM('owner','member') NOT NULL DEFAULT 'member',
  joined_at       DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (team_id, user_id),
  KEY idx_member_user (user_id),
  CONSTRAINT fk_member_team FOREIGN KEY (team_id) REFERENCES teams (team_id) ON DELETE CASCADE,
  CONSTRAINT fk_member_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 5. Class schedule (weekly time slots) — DFD "Class Schedule DB"
-- ---------------------------------------------------------------------
CREATE TABLE class_schedules (
  schedule_id     INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  team_id         INT UNSIGNED  NOT NULL,
  day_of_week     TINYINT UNSIGNED NOT NULL COMMENT '0 = Sunday ... 6 = Saturday',
  start_time      TIME          NOT NULL,
  end_time        TIME          NOT NULL,
  PRIMARY KEY (schedule_id),
  KEY idx_schedule_team (team_id, day_of_week),
  CONSTRAINT fk_schedule_team FOREIGN KEY (team_id) REFERENCES teams (team_id) ON DELETE CASCADE,
  CONSTRAINT chk_schedule_day CHECK (day_of_week BETWEEN 0 AND 6),
  CONSTRAINT chk_schedule_time CHECK (end_time > start_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 6. Channels, posts (conversations in a team), files, assignments
-- ---------------------------------------------------------------------
CREATE TABLE channels (
  channel_id      INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  team_id         INT UNSIGNED  NOT NULL,
  name            VARCHAR(80)   NOT NULL,
  description     VARCHAR(300)  NULL,
  is_general      TINYINT(1)    NOT NULL DEFAULT 0,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (channel_id),
  UNIQUE KEY uq_channel_name (team_id, name),
  CONSTRAINT fk_channel_team FOREIGN KEY (team_id) REFERENCES teams (team_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE files (
  file_id         INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  team_id         INT UNSIGNED  NULL,
  channel_id      INT UNSIGNED  NULL,
  uploader_id     INT UNSIGNED  NOT NULL,
  original_name   VARCHAR(255)  NOT NULL,
  stored_name     VARCHAR(80)   NOT NULL,
  mime            VARCHAR(120)  NOT NULL DEFAULT 'application/octet-stream',
  size_bytes      INT UNSIGNED  NOT NULL DEFAULT 0,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (file_id),
  UNIQUE KEY uq_file_stored (stored_name),
  KEY idx_file_team (team_id, created_at),
  CONSTRAINT fk_file_team     FOREIGN KEY (team_id)     REFERENCES teams (team_id)       ON DELETE CASCADE,
  CONSTRAINT fk_file_channel  FOREIGN KEY (channel_id)  REFERENCES channels (channel_id) ON DELETE SET NULL,
  CONSTRAINT fk_file_uploader FOREIGN KEY (uploader_id) REFERENCES users (user_id)       ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE posts (
  post_id         INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  channel_id      INT UNSIGNED  NOT NULL,
  author_id       INT UNSIGNED  NOT NULL,
  parent_id       INT UNSIGNED  NULL COMMENT 'NULL = new conversation, else reply',
  kind            ENUM('message','meeting','assignment','file') NOT NULL DEFAULT 'message',
  ref_id          INT UNSIGNED  NULL COMMENT 'session_id / assignment_id / file_id for cards',
  body            TEXT          NOT NULL,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  edited_at       DATETIME      NULL,
  PRIMARY KEY (post_id),
  KEY idx_post_channel (channel_id, parent_id, created_at),
  CONSTRAINT fk_post_channel FOREIGN KEY (channel_id) REFERENCES channels (channel_id) ON DELETE CASCADE,
  CONSTRAINT fk_post_author  FOREIGN KEY (author_id)  REFERENCES users (user_id)       ON DELETE CASCADE,
  CONSTRAINT fk_post_parent  FOREIGN KEY (parent_id)  REFERENCES posts (post_id)       ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE assignments (
  assignment_id   INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  team_id         INT UNSIGNED  NOT NULL,
  creator_id      INT UNSIGNED  NOT NULL,
  title           VARCHAR(200)  NOT NULL,
  instructions    TEXT          NULL,
  due_at          DATETIME      NULL,
  points          SMALLINT UNSIGNED NULL,
  file_id         INT UNSIGNED  NULL,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (assignment_id),
  KEY idx_assignment_team (team_id, due_at),
  CONSTRAINT fk_assignment_team    FOREIGN KEY (team_id)    REFERENCES teams (team_id) ON DELETE CASCADE,
  CONSTRAINT fk_assignment_creator FOREIGN KEY (creator_id) REFERENCES users (user_id) ON DELETE CASCADE,
  CONSTRAINT fk_assignment_file    FOREIGN KEY (file_id)    REFERENCES files (file_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE submissions (
  submission_id   INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  assignment_id   INT UNSIGNED  NOT NULL,
  student_id      INT UNSIGNED  NOT NULL,
  body            TEXT          NULL,
  file_id         INT UNSIGNED  NULL,
  submitted_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  grade           DECIMAL(6,2)  NULL,
  feedback        VARCHAR(1000) NULL,
  graded_at       DATETIME      NULL,
  PRIMARY KEY (submission_id),
  UNIQUE KEY uq_submission (assignment_id, student_id),
  CONSTRAINT fk_submission_assignment FOREIGN KEY (assignment_id) REFERENCES assignments (assignment_id) ON DELETE CASCADE,
  CONSTRAINT fk_submission_student    FOREIGN KEY (student_id)    REFERENCES students (student_id)       ON DELETE CASCADE,
  CONSTRAINT fk_submission_file       FOREIGN KEY (file_id)       REFERENCES files (file_id)             ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 7. Session = meeting (class diagram: id, start, end, status)
--    scheduled → live → ended. video_mode: LiveKit Cloud or peer-to-peer.
-- ---------------------------------------------------------------------
CREATE TABLE sessions (
  session_id      INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  team_id         INT UNSIGNED  NOT NULL,
  channel_id      INT UNSIGNED  NULL,
  created_by      INT UNSIGNED  NOT NULL,
  title           VARCHAR(200)  NOT NULL,
  scheduled_start DATETIME      NULL,
  scheduled_end   DATETIME      NULL,
  start_time      DATETIME      NULL,
  end_time        DATETIME      NULL,
  status          ENUM('scheduled','live','ended') NOT NULL DEFAULT 'scheduled',
  video_mode      ENUM('livekit','p2p') NOT NULL DEFAULT 'p2p',
  allow_student_share TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'students may share their screen',
  allow_student_draw  TINYINT(1) NOT NULL DEFAULT 0 COMMENT 'students may draw on the whiteboard',
  nudges              TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'remind distracted/sleeping students',
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (session_id),
  KEY idx_session_team (team_id, status),
  KEY idx_session_schedule (scheduled_start),
  CONSTRAINT fk_session_team    FOREIGN KEY (team_id)    REFERENCES teams (team_id)       ON DELETE CASCADE,
  CONSTRAINT fk_session_channel FOREIGN KEY (channel_id) REFERENCES channels (channel_id) ON DELETE SET NULL,
  CONSTRAINT fk_session_creator FOREIGN KEY (created_by) REFERENCES users (user_id)       ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE meeting_messages (
  message_id      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  session_id      INT UNSIGNED  NOT NULL,
  user_id         INT UNSIGNED  NOT NULL,
  body            VARCHAR(2000) NOT NULL,
  file_id         INT UNSIGNED  NULL COMMENT 'file shared in the meeting chat',
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (message_id),
  KEY idx_meeting_message (session_id, message_id),
  CONSTRAINT fk_mm_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
  CONSTRAINT fk_mm_user    FOREIGN KEY (user_id)    REFERENCES users (user_id)       ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 8. Attendance (markAttendance, attendancePercentage, syncedToLMS)
-- ---------------------------------------------------------------------
CREATE TABLE attendance (
  attendance_id          INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  session_id             INT UNSIGNED  NOT NULL,
  student_id             INT UNSIGNED  NOT NULL,
  joined_at              DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  left_at                DATETIME      NULL,
  present_seconds        INT UNSIGNED  NOT NULL DEFAULT 0,
  attendance_percentage  DECIMAL(5,2)  NOT NULL DEFAULT 0.00,
  status                 ENUM('present','partial','absent') NOT NULL DEFAULT 'absent',
  face_verified          TINYINT(1)    NOT NULL DEFAULT 0,
  approved_off_seconds   INT UNSIGNED  NOT NULL DEFAULT 0 COMMENT 'camera off with the teacher''s permission (not verified presence)',
  unavailable_seconds    INT UNSIGNED  NOT NULL DEFAULT 0 COMMENT 'camera unavailable: disconnected, denied or off without permission',
  disconnected_seconds   INT UNSIGNED  NOT NULL DEFAULT 0 COMMENT 'network connection lost during the class',
  synced_to_lms          TINYINT(1)    NOT NULL DEFAULT 0,
  PRIMARY KEY (attendance_id),
  UNIQUE KEY uq_attendance (session_id, student_id),
  KEY idx_attendance_student (student_id),
  CONSTRAINT fk_attendance_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
  CONSTRAINT fk_attendance_student FOREIGN KEY (student_id) REFERENCES students (student_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 9. EngagementRecord (one row per analysis window, every 2–3 s)
-- ---------------------------------------------------------------------
CREATE TABLE engagement_records (
  record_id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  session_id           INT UNSIGNED  NOT NULL,
  student_id           INT UNSIGNED  NOT NULL,
  `timestamp`          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  status               ENUM('present','absent','distracted','sleeping') NOT NULL,
  attention_score      DECIMAL(5,2)  NOT NULL DEFAULT 0.00,
  eye_aspect_ratio     DECIMAL(5,3)  NULL,
  mouth_aspect_ratio   DECIMAL(5,3)  NULL,
  head_yaw             DECIMAL(6,2)  NULL,
  head_pitch           DECIMAL(6,2)  NULL,
  gaze_offset          DECIMAL(5,3)  NULL COMMENT 'horizontal iris offset (-1 left .. 1 right)',
  posture_score        DECIMAL(5,2)  NULL COMMENT 'horizontal drift of the face from the camera axis, % of frame width',
  faces_count          TINYINT UNSIGNED NOT NULL DEFAULT 0,
  identity_similarity  DECIMAL(5,3)  NULL COMMENT 'SFace cosine similarity to the registered face (higher = better)',
  identity_confidence  DECIMAL(6,2)  NULL COMMENT 'LBPH distance (lower = better match)',
  detected_objects     TEXT          NULL COMMENT 'JSON list from YOLOv8',
  PRIMARY KEY (record_id),
  KEY idx_engagement_session (session_id, student_id, `timestamp`),
  CONSTRAINT fk_engagement_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
  CONSTRAINT fk_engagement_student FOREIGN KEY (student_id) REFERENCES students (student_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 10. Alert (sendToInstructor / acknowledge)
-- ---------------------------------------------------------------------
CREATE TABLE alerts (
  alert_id          INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  session_id        INT UNSIGNED  NOT NULL,
  student_id        INT UNSIGNED  NOT NULL,
  type              ENUM('sleeping','distracted','absent','phone_detected','multiple_faces','unknown_face','left_class','camera_unavailable','camera_request') NOT NULL,
  severity          ENUM('low','medium','high') NOT NULL DEFAULT 'medium',
  message           VARCHAR(255)  NOT NULL,
  detected_objects  TEXT          NULL,
  acknowledged      TINYINT(1)    NOT NULL DEFAULT 0,
  acknowledged_at   DATETIME      NULL,
  created_at        DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (alert_id),
  KEY idx_alert_session (session_id, acknowledged, created_at),
  KEY idx_alert_student (student_id),
  CONSTRAINT fk_alert_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
  CONSTRAINT fk_alert_student FOREIGN KEY (student_id) REFERENCES students (student_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 11. Private chat (1:1) and the Activity feed
-- ---------------------------------------------------------------------
CREATE TABLE conversations (
  conversation_id INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  user_low        INT UNSIGNED  NOT NULL COMMENT 'smaller user_id of the pair',
  user_high       INT UNSIGNED  NOT NULL,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_message_at DATETIME      NULL,
  PRIMARY KEY (conversation_id),
  UNIQUE KEY uq_conversation_pair (user_low, user_high),
  KEY idx_conversation_high (user_high),
  CONSTRAINT fk_conv_low  FOREIGN KEY (user_low)  REFERENCES users (user_id) ON DELETE CASCADE,
  CONSTRAINT fk_conv_high FOREIGN KEY (user_high) REFERENCES users (user_id) ON DELETE CASCADE,
  CONSTRAINT chk_conv_pair CHECK (user_low < user_high)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE messages (
  message_id      BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  conversation_id INT UNSIGNED  NOT NULL,
  sender_id       INT UNSIGNED  NOT NULL,
  body            VARCHAR(4000) NOT NULL,
  file_id         INT UNSIGNED  NULL COMMENT 'file shared in private chat',
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  read_at         DATETIME      NULL,
  PRIMARY KEY (message_id),
  KEY idx_message_conversation (conversation_id, message_id),
  CONSTRAINT fk_message_conversation FOREIGN KEY (conversation_id) REFERENCES conversations (conversation_id) ON DELETE CASCADE,
  CONSTRAINT fk_message_sender       FOREIGN KEY (sender_id)       REFERENCES users (user_id)                 ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE notifications (
  notification_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id         INT UNSIGNED  NOT NULL,
  actor_id        INT UNSIGNED  NULL,
  kind            VARCHAR(30)   NOT NULL COMMENT 'post, reply, meeting, assignment, grade, alert, team',
  title           VARCHAR(200)  NOT NULL,
  body            VARCHAR(300)  NULL,
  link            VARCHAR(255)  NULL,
  is_read         TINYINT(1)    NOT NULL DEFAULT 0,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (notification_id),
  KEY idx_notification_user (user_id, is_read, notification_id),
  CONSTRAINT fk_notification_user  FOREIGN KEY (user_id)  REFERENCES users (user_id) ON DELETE CASCADE,
  CONSTRAINT fk_notification_actor FOREIGN KEY (actor_id) REFERENCES users (user_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 12. ActivityLog (logActivity / exportLogs)
-- ---------------------------------------------------------------------
CREATE TABLE activity_logs (
  log_id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id         INT UNSIGNED  NULL,
  session_id      INT UNSIGNED  NULL,
  type            VARCHAR(40)   NOT NULL,
  description     VARCHAR(255)  NOT NULL,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (log_id),
  KEY idx_log_session (session_id, created_at),
  KEY idx_log_user (user_id, created_at),
  CONSTRAINT fk_log_user    FOREIGN KEY (user_id)    REFERENCES users (user_id)       ON DELETE SET NULL,
  CONSTRAINT fk_log_session FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 13. Report (generate / export: CSV and PDF files under reports/)
-- ---------------------------------------------------------------------
CREATE TABLE reports (
  report_id       INT UNSIGNED  NOT NULL AUTO_INCREMENT,
  instructor_id   INT UNSIGNED  NOT NULL,
  session_id      INT UNSIGNED  NULL,
  type            ENUM('attendance_csv','engagement_csv','session_pdf','accuracy_csv','register_csv') NOT NULL,
  file_path       VARCHAR(255)  NOT NULL,
  created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (report_id),
  KEY idx_report_instructor (instructor_id, created_at),
  CONSTRAINT fk_report_instructor FOREIGN KEY (instructor_id) REFERENCES instructors (instructor_id) ON DELETE CASCADE,
  CONSTRAINT fk_report_session    FOREIGN KEY (session_id)    REFERENCES sessions (session_id)       ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 15. Whiteboard (one per meeting; drawing operations as JSON)
-- ---------------------------------------------------------------------
CREATE TABLE whiteboards (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- 16. Live polls / quick quizzes in meetings
-- ---------------------------------------------------------------------
CREATE TABLE polls (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE poll_votes (
  poll_id         INT UNSIGNED  NOT NULL,
  user_id         INT UNSIGNED  NOT NULL,
  option_index    TINYINT UNSIGNED NOT NULL,
  voted_at        DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (poll_id, user_id),
  CONSTRAINT fk_vote_poll FOREIGN KEY (poll_id) REFERENCES polls (poll_id) ON DELETE CASCADE,
  CONSTRAINT fk_vote_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- Dashboard view (class diagram: classAverageAttention, presentCount,
-- distractedCount). Status = each student's latest record in the session.
-- ---------------------------------------------------------------------
CREATE VIEW v_session_dashboard AS
SELECT
  s.session_id,
  s.team_id,
  s.title,
  s.status                                                      AS session_status,
  (SELECT COUNT(*) FROM team_members m WHERE m.team_id = s.team_id AND m.role = 'member') AS total_students,
  COUNT(DISTINCT er.student_id)                                 AS students_seen,
  SUM(er.status = 'present')                                    AS present_count,
  SUM(er.status = 'distracted')                                 AS distracted_count,
  SUM(er.status = 'sleeping')                                   AS sleeping_count,
  SUM(er.status = 'absent')                                     AS absent_count,
  ROUND(AVG(er.attention_score), 2)                             AS class_average_attention
FROM sessions s
LEFT JOIN engagement_records er
  ON er.session_id = s.session_id
 AND er.record_id = (SELECT MAX(x.record_id) FROM engagement_records x
                      WHERE x.session_id = er.session_id AND x.student_id = er.student_id)
GROUP BY s.session_id, s.team_id, s.title, s.status;

-- =====================================================================
-- v6: control center, audio intelligence, classroom camera, recordings, audit log
-- (EDUWatch also adds these automatically when it starts on an older database)
-- =====================================================================

CREATE TABLE team_settings (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE activity_events (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE audio_stats (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE room_summaries (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE room_observations (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE recordings (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE audit_log (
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE sessions ADD COLUMN monitoring_enabled TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'engagement analysis running';

ALTER TABLE sessions ADD COLUMN allow_student_cam TINYINT(1) NOT NULL DEFAULT 1;

ALTER TABLE sessions ADD COLUMN allow_student_mic TINYINT(1) NOT NULL DEFAULT 1;

ALTER TABLE sessions ADD COLUMN audio_analysis TINYINT(1) NOT NULL DEFAULT 1;

ALTER TABLE sessions ADD COLUMN allow_student_record TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'students may record the class for themselves';

ALTER TABLE sessions ADD COLUMN students_see_each_other TINYINT(1) NOT NULL DEFAULT 1 COMMENT 'students receive each other camera and sound';

ALTER TABLE engagement_records ADD COLUMN movement DECIMAL(6,2) NULL COMMENT 'average face movement, % of frame width per frame';

ALTER TABLE engagement_records ADD COLUMN confidence DECIMAL(4,3) NULL COMMENT 'share of frames supporting the decision';

ALTER TABLE engagement_records ADD COLUMN source ENUM('device','room') NOT NULL DEFAULT 'device';

ALTER TABLE engagement_records ADD INDEX idx_engagement_student_time (student_id, `timestamp`);

ALTER TABLE engagement_records ADD INDEX idx_engagement_session_time (session_id, `timestamp`);

ALTER TABLE alerts ADD INDEX idx_alert_session_student (session_id, student_id, type);

ALTER TABLE meeting_messages ADD INDEX idx_mm_user (session_id, user_id);

ALTER TABLE reports MODIFY COLUMN type ENUM('attendance_csv','engagement_csv','session_pdf','accuracy_csv','register_csv','student_pdf','teacher_pdf','classroom_pdf','activity_csv') NOT NULL;

-- ---------------------------------------------------------------------
-- v7: teacher-controlled camera permissions and camera status history
-- ---------------------------------------------------------------------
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
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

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
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

