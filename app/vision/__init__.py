"""Shared computer-vision models (one face engine + one YOLO detector per server)."""
from .face import FaceEngine
from .objects import ObjectDetector

_faces = None
_detector = None


def init(app):
    global _faces, _detector
    _faces = FaceEngine(app.config['MODELS_DIR'], app.config['DATASET_DIR'], app.config['SFACE_THRESHOLD'])
    _detector = None if app.config.get('DISABLE_YOLO') else ObjectDetector(app.config['YOLO_MODEL'], app.config['MODELS_DIR'],
                                                                             conf=app.config.get('YOLO_CONFIDENCE', 0.45))


def load_gallery():
    """Load every registered student's SFace embeddings from MySQL into memory."""
    from .. import db
    rows = db.query('SELECT student_id, facial_embedding FROM students WHERE face_registered = 1 AND facial_embedding IS NOT NULL')
    for r in rows:
        _faces.set_gallery(r['student_id'], _faces.unpack(r['facial_embedding']))
    return len(rows)


def faces():
    return _faces


def detector():
    return _detector


CFG_KEYS = ('ANALYSIS_FPS', 'WINDOW_SECONDS', 'EAR_THRESHOLD', 'EAR_RATIO', 'MAR_THRESHOLD', 'YAW_THRESHOLD',
            'PITCH_THRESHOLD', 'GAZE_THRESHOLD', 'DRIFT_THRESHOLD', 'SFACE_THRESHOLD', 'LBPH_THRESHOLD',
            'CONFIRM_WINDOWS', 'SLEEP_ALERT_SECONDS', 'DISTRACT_ALERT_SECONDS', 'ABSENT_ALERT_SECONDS', 'YOLO_EVERY',
            'YOLO_CONFIDENCE', 'YOLO_PHONE_CONFIDENCE', 'MOVEMENT_THRESHOLD', 'ROOM_CONFIDENCE', 'ROOM_YAW_RATIO')


def engine_config(app_config, team_settings=None):
    """Engine thresholds; a team's Control-center settings override the server defaults."""
    cfg = {k: app_config[k] for k in CFG_KEYS}
    cfg['YOLO_ENABLED'] = True
    if team_settings:
        cfg['YOLO_ENABLED'] = bool(team_settings.get('yolo_enabled', 1))
        if team_settings.get('yolo_confidence') is not None:
            cfg['YOLO_CONFIDENCE'] = float(team_settings['yolo_confidence'])
            cfg['ROOM_CONFIDENCE'] = min(cfg['ROOM_CONFIDENCE'], cfg['YOLO_CONFIDENCE'])
        if team_settings.get('phone_confidence') is not None:
            cfg['YOLO_PHONE_CONFIDENCE'] = float(team_settings['phone_confidence'])
    return cfg
