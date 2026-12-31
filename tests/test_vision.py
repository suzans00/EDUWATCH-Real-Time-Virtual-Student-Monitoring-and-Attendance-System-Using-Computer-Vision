"""Real image tests: YuNet detection, SFace recognition, LBPH baseline, MediaPipe metrics + calibration."""
from app.vision.behavior import BehaviorAnalyzer
from app.vision.face import FaceEngine, haar_faces, preprocess
from conftest import blank_image, face_image, jpeg, models_dir


def engine(tmp_path):
    return FaceEngine(models_dir(tmp_path), tmp_path / 'dataset')


def test_detection(tmp_path):
    fe = engine(tmp_path)
    assert fe.detector_name == 'YuNet'
    assert len(fe.detect(face_image())) == 1
    assert fe.detect(blank_image()) == []
    assert len(haar_faces(preprocess(face_image()))) >= 1                 # report baseline still works


def test_mediapipe_metrics(tmp_path):
    b = BehaviorAnalyzer(static=True)
    m = b.analyze(face_image())
    assert m.faces == 1 and 0.1 < m.ear < 0.5 and abs(m.yaw) < 30 and m.drift < 10 and m.gaze is not None
    m2 = b.analyze(face_image(shift=290, size=(900, 480)))
    b.close()
    assert m2.drift > 25


def test_register_recognise_and_reject_other_person(tmp_path):
    import cv2
    from skimage import data
    fe = engine(tmp_path)
    frames = [jpeg(face_image(shift=s, brightness=b)) for s in (-20, -10, 0, 10, 20) for b in (-15, 0, 15)]
    b = BehaviorAnalyzer(static=True)
    res = fe.register(7, frames, analyzer=b)
    b.close()
    assert res['ok'] and res['embeddings'].shape[1] == 128
    assert res['baseline']['ear'] > 0.2                                      # calibration measured
    same = face_image(shift=5)
    assert fe.similarity(7, fe.embed(same, fe.detect(same)[0])) > 0.8
    other = cv2.cvtColor(data.camera(), cv2.COLOR_GRAY2BGR)                  # a different person
    assert fe.similarity(7, fe.embed(other, fe.detect(other)[0])) < 0.363
    # packing round-trip (MySQL LONGBLOB)
    assert (fe.unpack(fe.pack(res['embeddings'])) == res['embeddings']).all()
    # LBPH baseline trained too
    assert (tmp_path / 'models' / 'trainer.yml').exists()


def test_register_rejects_frames_without_face(tmp_path):
    res = engine(tmp_path).register(3, [jpeg(blank_image())] * 15)
    assert not res['ok'] and res['rejected']['no_face'] == 15
