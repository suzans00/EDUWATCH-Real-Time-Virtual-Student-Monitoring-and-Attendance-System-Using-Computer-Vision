"""EDUWatch configuration — read from environment variables / .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / '.env')


def _f(name, default):
    return float(os.environ.get(name, default))


def _i(name, default):
    return int(float(os.environ.get(name, default)))


def _b(name, default='false'):
    return os.environ.get(name, default).strip().lower() in ('1', 'true', 'yes', 'on')


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-only-secret-change-me')
    DB_HOST = os.environ.get('DB_HOST', '127.0.0.1')
    DB_PORT = _i('DB_PORT', 3306)
    DB_USER = os.environ.get('DB_USER', 'root')
    DB_PASSWORD = os.environ.get('DB_PASSWORD', '')
    DB_NAME = os.environ.get('DB_NAME', 'eduwatch')

    HOST = os.environ.get('HOST', '0.0.0.0')
    PORT = _i('PORT', 5000)                            # http://localhost:5000 (this computer)
    HTTPS_ENABLED = _b('HTTPS_ENABLED', 'true')        # https://<this computer's IP>:5443 for everyone else
    HTTPS_PORT = _i('HTTPS_PORT', 5443)
    PUBLIC_URL = os.environ.get('PUBLIC_URL', '').strip().rstrip('/')
    CERT_FILE = os.environ.get('CERT_FILE', '').strip()     # optional real certificate (if you own a domain)
    KEY_FILE = os.environ.get('KEY_FILE', '').strip()
    CERT_DIR = Path(os.environ.get('CERT_DIR', BASE_DIR / 'certs'))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _b('COOKIE_SECURE')
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 14      # "keep me signed in" = 14 days
    MAX_CONTENT_LENGTH = 30 * 1024 * 1024               # uploads + face registration
    MAX_UPLOAD_MB = _i('MAX_UPLOAD_MB', 25)

    DATASET_DIR = Path(os.environ.get('DATASET_DIR', BASE_DIR / 'dataset'))
    MODELS_DIR = Path(os.environ.get('MODELS_DIR', BASE_DIR / 'models'))
    REPORTS_DIR = Path(os.environ.get('REPORTS_DIR') or BASE_DIR / 'reports')
    UPLOAD_DIR = Path(os.environ.get('UPLOAD_DIR') or BASE_DIR / 'uploads')

    # ---- live video ----
    # auto = LiveKit when LIVEKIT_* is filled in, otherwise peer-to-peer.
    VIDEO_MODE = os.environ.get('VIDEO_MODE', 'auto').strip().lower()
    LIVEKIT_URL = os.environ.get('LIVEKIT_URL', '').strip()
    LIVEKIT_API_KEY = os.environ.get('LIVEKIT_API_KEY', '').strip()
    LIVEKIT_API_SECRET = os.environ.get('LIVEKIT_API_SECRET', '').strip()
    # Peer-to-peer media first; when a direct connection fails EDUWatch relays video and audio
    # itself over the same address (MEDIA_MODE=auto). 'relay' = always through EDUWatch, 'p2p' = never.
    MEDIA_MODE = os.environ.get('MEDIA_MODE', 'auto').strip().lower()
    P2P_TIMEOUT_SECONDS = _f('P2P_TIMEOUT_SECONDS', 10)
    RELAY_QUALITY = os.environ.get('RELAY_QUALITY', 'medium').strip().lower()     # low | medium | high
    STUN_URLS = [u.strip() for u in os.environ.get('STUN_URLS', 'stun:stun.l.google.com:19302').split(',') if u.strip()]
    TURN_URL = os.environ.get('TURN_URL', '').strip()
    TURN_USERNAME = os.environ.get('TURN_USERNAME', '').strip()
    TURN_PASSWORD = os.environ.get('TURN_PASSWORD', '').strip()
    # coturn "use-auth-secret": EDUWatch hands each browser a TURN password that expires (no fixed password in pages).
    TURN_SECRET = os.environ.get('TURN_SECRET', '').strip()
    TURN_TTL = int(os.environ.get('TURN_TTL') or 12 * 3600)

    # ---- computer vision ----
    ANALYSIS_FPS = _f('ANALYSIS_FPS', 2)
    ANALYSIS_WORKERS = _i('ANALYSIS_WORKERS', 4)
    WINDOW_SECONDS = _f('WINDOW_SECONDS', 3)
    EAR_THRESHOLD = _f('EAR_THRESHOLD', 0.21)          # used until a student is calibrated
    EAR_RATIO = _f('EAR_RATIO', 0.72)                  # calibrated: closed if EAR < 72 % of the student's open-eye EAR
    MAR_THRESHOLD = _f('MAR_THRESHOLD', 0.60)
    YAW_THRESHOLD = _f('YAW_THRESHOLD', 25)
    PITCH_THRESHOLD = _f('PITCH_THRESHOLD', 20)
    GAZE_THRESHOLD = _f('GAZE_THRESHOLD', 0.38)
    DRIFT_THRESHOLD = _f('DRIFT_THRESHOLD', 25)
    SFACE_THRESHOLD = _f('SFACE_THRESHOLD', 0.363)     # OpenCV's cosine threshold for SFace
    LBPH_THRESHOLD = _f('LBPH_THRESHOLD', 70)
    CONFIRM_WINDOWS = _i('CONFIRM_WINDOWS', 2)         # windows a new state must last before it is reported
    SLEEP_ALERT_SECONDS = _f('SLEEP_ALERT_SECONDS', 6)
    DISTRACT_ALERT_SECONDS = _f('DISTRACT_ALERT_SECONDS', 10)
    ABSENT_ALERT_SECONDS = _f('ABSENT_ALERT_SECONDS', 15)
    RECONNECT_GRACE_SECONDS = _f('RECONNECT_GRACE_SECONDS', 30)   # a dropped connection is not "left" until this passes
    ATTENDANCE_PRESENT_PCT = _f('ATTENDANCE_PRESENT_PCT', 75)
    ATTENDANCE_PARTIAL_PCT = _f('ATTENDANCE_PARTIAL_PCT', 25)

    # YOLOv8n runs from models/yolov8n.onnx through OpenCV (no PyTorch needed).
    # yolov8s finds about twice as many phones as yolov8n (COCO test, see UPGRADE-v6.md); yolov8n.pt = faster, for slow PCs.
    YOLO_MODEL = os.environ.get('YOLO_MODEL', 'yolov8s.pt')
    YOLO_EVERY = _i('YOLO_EVERY', 4)                   # used only for old clients; browsers send a sharp 640-px frame every 2 s
    YOLO_CONFIDENCE = _f('YOLO_CONFIDENCE', 0.45)      # books, laptops, people (each team can change it)
    YOLO_PHONE_CONFIDENCE = _f('YOLO_PHONE_CONFIDENCE', 0.35)   # phones are small, so they get their own lower threshold
    DISABLE_YOLO = _b('DISABLE_YOLO')
    MOVEMENT_THRESHOLD = _f('MOVEMENT_THRESHOLD', 6)   # face moved > 6 % of the frame width per frame = high movement

    # ---- classroom camera (one device filming a real room) ----
    ROOM_FPS = _f('ROOM_FPS', 1)
    ROOM_CONFIDENCE = _f('ROOM_CONFIDENCE', 0.40)      # person detection confidence in room mode
    ROOM_YAW_RATIO = _f('ROOM_YAW_RATIO', 0.35)        # nose offset / eye distance beyond this = head turned away

    # ---- audio intelligence ----
    AUDIO_REPORT_SECONDS = _f('AUDIO_REPORT_SECONDS', 5)

    # ---- recordings ----
    RECORDINGS_DIR = Path(os.environ.get('RECORDINGS_DIR') or BASE_DIR / 'recordings')
    RECORDING_RETENTION_DAYS = _i('RECORDING_RETENTION_DAYS', 30)   # default; each team can change it
    CAMERA_LOG_RETENTION_DAYS = _i('CAMERA_LOG_RETENTION_DAYS', 365)  # camera status history kept this long (0 = keep)
    LOGIN_IP_FAIL_LIMIT = _i('LOGIN_IP_FAIL_LIMIT', 50)              # failed sign-ins per IP in 15 min, any account
    RECORDING_MAX_MB = _i('RECORDING_MAX_MB', 4000)
    RECORDING_STALE_SECONDS = _i('RECORDING_STALE_SECONDS', 120)   # no upload for this long = interrupted

    # ---- logs and backups ----
    LOG_DIR = Path(os.environ.get('LOG_DIR') or BASE_DIR / 'logs')
    BACKUP_DIR = Path(os.environ.get('BACKUP_DIR') or BASE_DIR / 'backups')

    # ---- classroom features ----
    NUDGE_SECONDS = _f('NUDGE_SECONDS', 20)            # remind a student after this long distracted/sleeping (0 = off)
