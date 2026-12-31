"""
Test fixtures. Tests need a running MySQL/MariaDB (e.g. XAMPP) and create a
separate database `eduwatch_test` from database/eduwatch.sql — your real
`eduwatch` database is never touched.

    set DB_USER / DB_PASSWORD if your MySQL root has a password, then:  pytest -q
"""
import os
import re
import sys
from pathlib import Path

import cv2
import numpy as np
import pymysql
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEST_DB = 'eduwatch_test'


def _db_settings():
    return dict(host=os.environ.get('DB_HOST', '127.0.0.1'), port=int(os.environ.get('DB_PORT', 3306)),
                user=os.environ.get('DB_USER', 'root'), password=os.environ.get('DB_PASSWORD', ''))


def load_schema():
    sql = (ROOT / 'database' / 'eduwatch.sql').read_text(encoding='utf-8')
    sql = re.sub(r'\beduwatch\b(?!_)', TEST_DB, sql)          # DROP/CREATE/USE eduwatch → eduwatch_test
    sql = '\n'.join(l for l in sql.splitlines() if not l.strip().startswith('--'))
    conn = pymysql.connect(**_db_settings(), autocommit=True)
    try:
        with conn.cursor() as cur:
            for stmt in [s.strip() for s in sql.split(';') if s.strip()]:
                cur.execute(stmt)
    finally:
        conn.close()


def models_dir(tmp):
    """Copy the shipped YuNet/SFace models into a temp models folder (LBPH trainer.yml is written there)."""
    import shutil
    d = tmp / 'models'
    d.mkdir(exist_ok=True)
    for f in (ROOT / 'models').glob('*.onnx'):
        shutil.copy(f, d / f.name)
    return d


@pytest.fixture(scope='session')
def app(tmp_path_factory):
    load_schema()
    from app import create_app
    tmp = tmp_path_factory.mktemp('ew')
    s = _db_settings()
    application = create_app({
        'TESTING': True, 'DISABLE_YOLO': True, 'SECRET_KEY': 'test',
        'DB_HOST': s['host'], 'DB_PORT': s['port'], 'DB_USER': s['user'], 'DB_PASSWORD': s['password'], 'DB_NAME': TEST_DB,
        'DATASET_DIR': tmp / 'dataset', 'MODELS_DIR': models_dir(tmp), 'REPORTS_DIR': tmp / 'reports',
        'UPLOAD_DIR': tmp / 'uploads', 'VIDEO_MODE': 'p2p', 'ANALYSIS_FPS': 2, 'CONFIRM_WINDOWS': 2,
        'RECORDINGS_DIR': tmp / 'recordings', 'LOG_DIR': tmp / 'logs', 'BACKUP_DIR': tmp / 'backups',
    })
    # create_app already called db.init_app with the overrides
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf(client):
    """Load a page so the session has a CSRF token, and return it."""
    with client.session_transaction() as s:
        if s.get('csrf_token'):
            return s['csrf_token']
    client.get('/register')
    with client.session_transaction() as s:
        return s['csrf_token']


def face_image(shift=0, brightness=0, size=(640, 480)):
    """A real photographed face (scikit-image's public-domain 'astronaut' test image)."""
    from skimage import data
    img = cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR)[20:300, 90:370]
    img = cv2.resize(img, (300, 300))
    canvas = np.full((size[1], size[0], 3), 200, np.uint8)
    x0, y0 = (size[0] - 300) // 2 + shift, (size[1] - 300) // 2
    canvas[y0:y0 + 300, x0:x0 + 300] = img
    if brightness:
        canvas = cv2.convertScaleAbs(canvas, alpha=1.0, beta=brightness)
    return canvas


def jpeg(img):
    ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    assert ok
    return buf.tobytes()


def blank_image():
    return np.full((480, 640, 3), 180, np.uint8)


def register(client, role, name, email, roll_no=None):
    token = csrf(client)
    data = {'csrf_token': token, 'role': role, 'name': name, 'email': email, 'password': 'secret123', 'confirm': 'secret123'}
    if roll_no:
        data['roll_no'] = roll_no
    return client.post(f'/register?role={role}', data=data)


def post(client, url, data=None, json=None):
    token = csrf(client)
    if json is not None:
        return client.post(url, json=json, headers={'X-CSRF-Token': token})
    return client.post(url, data={'csrf_token': token, **(data or {})})
