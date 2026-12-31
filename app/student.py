"""Student face registration: SFace embeddings + LBPH dataset + attention calibration."""
import base64
import binascii

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from . import db, vision
from .security import role_required, uid
from .vision.behavior import BehaviorAnalyzer

bp = Blueprint('student', __name__, url_prefix='/student')


def _me():
    return db.one("""SELECT u.user_id, u.name, s.roll_no, s.face_registered, s.face_samples, s.embedding_count, s.ear_baseline,
                            s.face_registered_at FROM users u JOIN students s ON s.student_id = u.user_id WHERE u.user_id = %s""", (uid(),))


@bp.get('/face')
@role_required('student')
def face():
    return render_template('student/face.html', me=_me(), sface=vision.faces().has_sface)


@bp.post('/api/face')
@role_required('student')
def api_face():
    payload = request.get_json(silent=True) or {}
    frames_b64 = payload.get('frames') or []
    if not isinstance(frames_b64, list) or not 10 <= len(frames_b64) <= 45:
        return jsonify(ok=False, error='Send between 10 and 45 webcam frames.'), 400
    frames = []
    for item in frames_b64:
        if not isinstance(item, str):
            return jsonify(ok=False, error='Bad frame data.'), 400
        try:
            frames.append(base64.b64decode(item.split(',', 1)[-1], validate=True))
        except (binascii.Error, ValueError):
            return jsonify(ok=False, error='Bad frame data.'), 400
    fe = vision.faces()
    analyzer = BehaviorAnalyzer(static=False)
    try:
        result = fe.register(uid(), frames, analyzer=analyzer)
    finally:
        analyzer.close()
    if not result['ok']:
        r = result['rejected']
        worst = max(r, key=r.get)
        hint = {'no_face': 'Face the camera in good, even light.', 'many_faces': 'Make sure only you are in view.',
                'blurry': 'Hold still — the photos were blurry.', 'bad_image': 'The camera images could not be read.'}[worst]
        return jsonify(ok=False, error=f"Only {result['usable']} usable photos (need {result['needed']}). {hint}"), 422
    b = result['baseline'] or {}
    embs = result['embeddings']
    db.execute("""UPDATE students SET face_registered = 1, face_samples = %s, facial_embedding = %s, embedding_count = %s,
                                      ear_baseline = %s, yaw_baseline = %s, pitch_baseline = %s, gaze_baseline = %s,
                                      face_registered_at = NOW()
                  WHERE student_id = %s""",
               (result['saved'], fe.pack(embs) if embs is not None else None, len(embs) if embs is not None else 0,
                b.get('ear'), b.get('yaw'), b.get('pitch'), b.get('gaze'), uid()))
    db.log('face_register', f"Face registered ({result['usable']} photos)", user_id=uid())
    return jsonify(ok=True, saved=result['saved'], calibrated=bool(b))


@bp.post('/face/delete')
@role_required('student')
def delete_face():
    vision.faces().remove(uid())
    db.execute("""UPDATE students SET face_registered = 0, face_samples = 0, facial_embedding = NULL, embedding_count = 0,
                  ear_baseline = NULL, yaw_baseline = NULL, pitch_baseline = NULL, gaze_baseline = NULL, face_registered_at = NULL
                  WHERE student_id = %s""", (uid(),))
    db.log('face_delete', 'Face data deleted', user_id=uid())
    flash('Your face photos and face profile were deleted.', 'success')
    return redirect(url_for('.face'))
