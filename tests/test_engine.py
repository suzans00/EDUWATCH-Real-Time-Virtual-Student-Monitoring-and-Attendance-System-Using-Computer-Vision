"""Fusion / decision rules of the vision engine, with hand-made frame features."""
from app.vision.engine import FrameFeatures, StudentMonitor

CFG = dict(ANALYSIS_FPS=1, WINDOW_SECONDS=3, EAR_THRESHOLD=0.21, EAR_RATIO=0.72, MAR_THRESHOLD=0.6, YAW_THRESHOLD=25,
           PITCH_THRESHOLD=20, GAZE_THRESHOLD=0.38, DRIFT_THRESHOLD=25, SFACE_THRESHOLD=0.363, LBPH_THRESHOLD=70,
           CONFIRM_WINDOWS=2, SLEEP_ALERT_SECONDS=6, DISTRACT_ALERT_SECONDS=10, ABSENT_ALERT_SECONDS=15, YOLO_EVERY=3)


class NoMesh:
    def close(self):
        pass


def monitor(baseline=None):
    return StudentMonitor(1, CFG, baseline=baseline, behavior=NoMesh())


def frames(t0, **kw):
    out = []
    for i in range(3):
        base = dict(ts=t0 + i, faces=1, ear=0.30, mar=0.2, yaw=2.0, pitch=3.0, gaze=0.0, drift=4.0)
        base.update(kw)
        out.append(FrameFeatures(**base))
    return out


def test_present():
    r = monitor().decide(frames(0), 3)
    assert r.status == r.raw_status == 'present' and r.attention == 100


def test_absent_when_no_face():
    r = monitor().decide(frames(0, faces=0, ear=None, mar=None, yaw=None, pitch=None, gaze=None, drift=None), 3)
    assert r.raw_status == 'absent' and r.attention == 0


def test_sleeping_eyes_closed():
    assert monitor().decide(frames(0, ear=0.12), 3).raw_status == 'sleeping'


def test_distracted_rules():
    assert monitor().decide(frames(0, yaw=40.0), 3).raw_status == 'distracted'
    assert monitor().decide(frames(0, pitch=-30.0), 3).raw_status == 'distracted'
    assert monitor().decide(frames(0, gaze=0.6), 3).raw_status == 'distracted'          # eyes looking aside
    assert monitor().decide(frames(0, drift=30.0), 3).raw_status == 'distracted'        # 25 % drift rule
    assert monitor().decide(frames(0, drift=20.0), 3).raw_status == 'present'


def test_calibration_makes_thresholds_personal():
    # A student with naturally narrow eyes (open EAR 0.20) is NOT sleeping at EAR 0.19 …
    narrow = monitor({'ear': 0.20, 'yaw': 0, 'pitch': 0, 'gaze': 0})
    assert narrow.decide(frames(0, ear=0.19), 3).raw_status == 'present'
    # … but the uncalibrated default (0.21) would call it sleeping.
    assert monitor().decide(frames(0, ear=0.19), 3).raw_status == 'sleeping'
    # A camera placed to the side: yaw 30° is that student's normal "looking at the screen".
    side = monitor({'ear': 0.3, 'yaw': 30, 'pitch': 0, 'gaze': 0})
    assert side.decide(frames(0, yaw=30.0), 3).raw_status == 'present'


def test_hysteresis_needs_two_windows():
    m = monitor()
    assert m.decide(frames(0), 3).status == 'present'
    r1 = m.decide(frames(3, yaw=45.0), 6)
    assert r1.raw_status == 'distracted' and r1.status == 'present'       # one glance is not reported
    r2 = m.decide(frames(6, yaw=45.0), 9)
    assert r2.status == 'distracted'
    assert m.decide(frames(9), 12).status == 'present'                    # back to present immediately


def test_phone_makes_distracted_with_alert():
    fs = frames(0)
    fs[1].objects = [{'name': 'cell phone', 'confidence': 0.9, 'bbox': [1, 2, 3, 4]}]
    r = monitor().decide(fs, 3)
    assert r.raw_status == 'distracted' and [a['type'] for a in r.alerts] == ['phone_detected']


def test_sleep_alert_once_per_streak():
    m = monitor()
    types = []
    for k in range(5):
        types += [a['type'] for a in m.decide(frames(3 * k, ear=0.1), 3 * k + 3).alerts]
    assert types.count('sleeping') == 1


def test_multiple_faces_alert():
    assert any(a['type'] == 'multiple_faces' for a in monitor().decide(frames(0, faces=2), 3).alerts)


def test_window_closes_after_window_seconds():
    m = monitor()
    out = [m.add(f) for f in frames(0)]
    assert out[:2] == [None, None] and out[2] is not None
