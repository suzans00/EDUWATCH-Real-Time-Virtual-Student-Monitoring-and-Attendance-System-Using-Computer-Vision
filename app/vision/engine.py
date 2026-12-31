"""
Behavioural feature fusion + attention decision — report §5.2.4 (Figure 5.4).

Each student's browser sends ~2 webcam frames per second. For every frame the
engine extracts features (face presence, identity, EAR, MAR, head pose, gaze, drift,
objects). Every WINDOW_SECONDS (3 s) they are fused into one decision:

    absent      no face in most frames
    sleeping    eyes closed in most frames (EAR below the student's own threshold),
                or half-closed while yawning
    distracted  looking away: head turned/tilted beyond the limits, eyes looking aside,
                face drifted > 25 % of the frame width, or a phone/book in view
    present     otherwise (attentive)

Accuracy measures
  • Per-student calibration: thresholds are relative to the student's own open-eye EAR and
    natural head angle/gaze (measured at face registration, or learnt in the first ~10 s).
  • Majority vote inside a window (a blink or a quick glance does not change the state).
  • Hysteresis: a new non-present state must hold for CONFIRM_WINDOWS windows before it is
    reported; returning to present is reported immediately.
  • Identity by SFace embeddings (deep model) with the LBPH result kept for comparison.

No database code here, so it can be unit-tested with plain images.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from .behavior import BehaviorAnalyzer
from .face import crop_face, decode_jpeg, preprocess

STATES = ('present', 'distracted', 'sleeping', 'absent')


@dataclass
class FrameFeatures:
    ts: float
    faces: int = 0
    ear: float | None = None
    mar: float | None = None
    yaw: float | None = None
    pitch: float | None = None
    gaze: float | None = None
    drift: float | None = None
    similarity: float | None = None     # SFace cosine to this student's registered face
    match: bool | None = None           # identity verified (None = not checked this frame)
    lbph_label: int | None = None
    lbph_distance: float | None = None
    objects: list = field(default_factory=list)
    movement: float | None = None       # face centre moved this far since the last frame (% of frame width)

    @property
    def present(self) -> bool:
        return self.faces > 0


@dataclass
class WindowResult:
    status: str                 # reported (after hysteresis)
    raw_status: str             # this window's own decision
    attention: float
    frames: int
    faces: int
    ear: float | None
    mar: float | None
    yaw: float | None
    pitch: float | None
    gaze: float | None
    drift: float | None
    similarity: float | None
    distance: float | None
    verified: bool
    objects: list
    alerts: list
    seconds: float
    calibrated: bool
    movement: float | None = None       # average face movement in the window (% of frame width per frame)
    high_movement: bool = False         # sustained unusual movement (2 windows), not counted as distraction alone
    confidence: float = 0.0             # share of the window's frames that support the decision (0–1)


def _avg(values):
    vals = [v for v in values if v is not None]
    return round(float(sum(vals) / len(vals)), 3) if vals else None


class Calibration:
    """The student's own 'looking at the screen, eyes open' reference."""

    def __init__(self, baseline=None):
        self.ear = self.yaw = self.pitch = self.gaze = None
        self.samples = []
        self.done = False
        if baseline and baseline.get('ear'):
            self.ear = float(baseline['ear'])
            self.yaw = float(baseline.get('yaw') or 0)
            self.pitch = float(baseline.get('pitch') or 0)
            self.gaze = float(baseline.get('gaze') or 0)
            self.done = True

    def observe(self, f: FrameFeatures):
        """Learn a baseline from the first ~20 frontal, open-eye frames when not registered."""
        if self.done or f.ear is None or f.yaw is None:
            return
        if abs(f.yaw) < 20 and abs(f.pitch or 0) < 25 and f.ear > 0.17:
            self.samples.append((f.ear, f.yaw, f.pitch or 0.0, f.gaze or 0.0))
        if len(self.samples) >= 20:
            a = np.array(self.samples)
            self.ear = float(np.percentile(a[:, 0], 60))
            self.yaw, self.pitch, self.gaze = (float(np.median(a[:, i])) for i in (1, 2, 3))
            self.done = True


class StudentMonitor:
    """Per-student state: rolling window, calibration, streak timers and alert cool-downs."""

    def __init__(self, student_id: int, cfg: dict, faces=None, detector=None, face_registered: bool = False,
                 baseline: dict | None = None, behavior: BehaviorAnalyzer | None = None):
        self.student_id = int(student_id)
        self.cfg = cfg
        self.faces = faces
        self.detector = detector
        self.face_registered = face_registered
        self.behavior = behavior or BehaviorAnalyzer()
        self.calib = Calibration(baseline)
        self.frames: list[FrameFeatures] = []
        self.window_start: float | None = None
        self.frame_no = 0
        self.attention = None
        self.verified = False
        self.verify_hits = 0
        self.mismatch_windows = 0
        self.reported = None
        self.pending, self.pending_n = None, 0
        self.since = {}
        self.alerted = set()
        self.cooldown = {}
        self.prev_centre = None
        self.move_windows = 0
        self.phone_hist = []                    # best phone confidence in each of the last YOLO runs (0 = none)
        self._lock = threading.Lock()          # close() waits for a frame that is still being analysed
        self.closed = False

    def close(self) -> None:
        with self._lock:
            self.closed = True
            self.behavior.close()

    # ---------------------------------------------------------------- thresholds
    def ear_threshold(self):
        c = self.cfg
        if self.calib.done and self.calib.ear:
            return min(0.27, max(0.12, self.calib.ear * c['EAR_RATIO']))
        return c['EAR_THRESHOLD']

    def looking_away(self, f: FrameFeatures) -> bool:
        c, k = self.cfg, self.calib
        yaw0 = k.yaw if k.done else 0.0
        pitch0 = k.pitch if k.done else 0.0
        gaze0 = k.gaze if k.done else 0.0
        if f.yaw is not None and abs(f.yaw - yaw0) > c['YAW_THRESHOLD']:
            return True
        if f.pitch is not None and abs(f.pitch - pitch0) > c['PITCH_THRESHOLD']:
            return True
        if f.gaze is not None and abs(f.gaze - gaze0) > c['GAZE_THRESHOLD'] and (f.ear or 0) > self.ear_threshold():
            return True
        return f.drift is not None and f.drift > c['DRIFT_THRESHOLD']

    # ---------------------------------------------------------------- 1. feature extraction
    def extract(self, bgr, ts: float, sharp: bool | None = None) -> FrameFeatures:
        c = self.cfg
        f = FrameFeatures(ts=ts)
        # face steps use a dim-corrected frame (with fallback); Face Mesh below keeps the original
        rows, fbgr = self.faces.detect_prepared(bgr) if self.faces is not None else ([], bgr)
        m = self.behavior.analyze(bgr)
        f.faces = max(m.faces, len(rows))
        f.ear, f.mar, f.yaw, f.pitch, f.gaze, f.drift = m.ear, m.mar, m.yaw, m.pitch, m.gaze, m.drift
        if f.drift is None and rows:
            x, _, w, _ = rows[0][:4]
            f.drift = round(abs(x + w / 2 - bgr.shape[1] / 2) / bgr.shape[1] * 100, 1)
        if rows:
            x, y, w, h = (float(v) for v in rows[0][:4])
            centre = (x + w / 2, y + h / 2)
            if self.prev_centre is not None:
                f.movement = round(float(np.hypot(centre[0] - self.prev_centre[0], centre[1] - self.prev_centre[1]))
                                   / bgr.shape[1] * 100, 2)
            self.prev_centre = centre
        else:
            self.prev_centre = None
        self.frame_no += 1
        # Identity every 2nd frame (SFace is the slowest step).
        if rows and self.faces is not None and self.frame_no % 2 == 1:
            emb = self.faces.embed(fbgr, rows[0])
            if emb is not None and self.face_registered:
                f.similarity = self.faces.similarity(self.student_id, emb)
                if f.similarity is not None:
                    f.match = f.similarity >= c['SFACE_THRESHOLD']
            if not self.faces.has_sface:
                # No SFace model file → fall back to the report's LBPH recogniser.
                label, dist = self.faces.lbph_predict(crop_face(preprocess(bgr), rows[0]))
                f.lbph_label, f.lbph_distance = label, dist
                if self.face_registered and self.student_id in self.faces.lbph_labels and label is not None:
                    f.match = label == self.student_id and dist < c['LBPH_THRESHOLD']
        run_yolo = sharp if sharp is not None else self.frame_no % max(1, int(c['YOLO_EVERY'])) == 0
        if self.detector is not None and self.detector.ready and c.get('YOLO_ENABLED', True) and run_yolo:
            f.objects = self.confirm_phone(self.detector.detect(
                bgr, conf=c.get('YOLO_CONFIDENCE'), class_conf={'cell phone': c.get('YOLO_PHONE_CONFIDENCE', 0.35)}))
        self.calib.observe(f)
        return f

    def confirm_phone(self, objects):
        """A phone counts when it is very clear (≥ 0.6) or seen in 2 of the last 3 detection runs —
        one uncertain frame never marks a student distracted."""
        best = max((o['confidence'] for o in objects if o['name'] == 'cell phone'), default=0.0)
        self.phone_hist = (self.phone_hist + [best])[-3:]
        confirmed = best >= 0.6 or (best > 0 and sum(1 for v in self.phone_hist if v > 0) >= 2)
        return [o for o in objects if o['name'] != 'cell phone' or confirmed]

    # ---------------------------------------------------------------- 2. feed a frame
    def process(self, data: bytes, ts: float | None = None, sharp: bool | None = None) -> WindowResult | None:
        ts = time.time() if ts is None else ts
        bgr = decode_jpeg(data)
        if bgr is None:
            return None
        if bgr.shape[1] > 640:                       # report §5.2.3: standardise input size
            scale = 640 / bgr.shape[1]
            bgr = cv2.resize(bgr, (640, int(bgr.shape[0] * scale)))
        with self._lock:
            if self.closed:                          # the student left while this frame was waiting
                return None
            return self.add(self.extract(bgr, ts, sharp))

    def add(self, f: FrameFeatures) -> WindowResult | None:
        if self.window_start is None:
            self.window_start = f.ts
        self.frames.append(f)
        if f.ts - self.window_start >= self.cfg['WINDOW_SECONDS'] - 1.0 / max(self.cfg['ANALYSIS_FPS'], 0.1) - 1e-6:
            res = self.decide(self.frames, f.ts)
            self.frames, self.window_start = [], None
            return res
        return None

    # ---------------------------------------------------------------- 3. fusion + decision
    def classify(self, frames: list[FrameFeatures]):
        c = self.cfg
        n = len(frames)
        seen = [f for f in frames if f.present]
        thr = self.ear_threshold()
        closed = [f for f in seen if f.ear is not None and f.ear < thr]
        yawning = [f for f in seen if f.mar is not None and f.mar > c['MAR_THRESHOLD']]
        away = [f for f in seen if f not in closed and self.looking_away(f)]
        objs = [o for f in frames for o in f.objects if o['name'] in ('cell phone', 'book', 'laptop')]
        attentive = [f for f in seen if f not in closed and f not in away]
        phone = [o for o in objs if o['name'] == 'cell phone']
        if not seen or len(seen) * 2 < n:
            status, support = 'absent', (n - len(seen)) / max(n, 1)
        elif len(closed) * 10 >= len(seen) * 6 or (len(closed) * 10 >= len(seen) * 4 and yawning):
            status, support = 'sleeping', len(closed) / len(seen)
        elif len(away) * 2 > len(seen) or phone:
            status = 'distracted'
            support = max(len(away) / len(seen), max((o['confidence'] for o in phone), default=0.0))
        else:
            status, support = 'present', len(attentive) / len(seen)
        score = 0.0 if status == 'absent' else 100.0 * len(attentive) / n
        if yawning:
            score = max(0.0, score - 15.0)
        if objs:
            score = min(score, 40.0)
        self.last_confidence = round(float(support), 2)
        return status, score, objs

    def decide(self, frames: list[FrameFeatures], now: float) -> WindowResult:
        raw, score, objs = self.classify(frames)
        self.attention = round(score if self.attention is None else 0.4 * self.attention + 0.6 * score, 1)

        # hysteresis
        need = max(1, int(self.cfg.get('CONFIRM_WINDOWS', 2)))
        if self.reported is None or raw == 'present':
            self.reported, self.pending, self.pending_n = raw, None, 0
        elif raw != self.reported:
            if raw == self.pending:
                self.pending_n += 1
            else:
                self.pending, self.pending_n = raw, 1
            if self.pending_n >= need:
                self.reported, self.pending, self.pending_n = raw, None, 0
        else:
            self.pending, self.pending_n = None, 0

        matches = [f.match for f in frames if f.match is not None]
        if matches:
            hits = sum(1 for m in matches if m)
            self.verify_hits += hits
            if self.verify_hits >= 2:
                self.verified = True
            self.mismatch_windows = self.mismatch_windows + 1 if (len(matches) - hits) * 2 > len(matches) else 0

        extra_people = [f for f in frames if f.faces >= 2 or sum(o['name'] == 'person' for o in f.objects) >= 2]
        alerts = self._alerts(self.reported, now, objs, extra_people, frames)
        seen = [f for f in frames if f.present]
        moves = [f.movement for f in frames if f.movement is not None]
        movement = round(float(sum(moves) / len(moves)), 2) if moves else None
        self.move_windows = self.move_windows + 1 if movement is not None and movement > self.cfg.get('MOVEMENT_THRESHOLD', 6) else 0
        return WindowResult(
            status=self.reported, raw_status=raw, attention=self.attention, frames=len(frames),
            faces=max((f.faces for f in frames), default=0),
            ear=_avg(f.ear for f in seen), mar=_avg(f.mar for f in seen), yaw=_avg(f.yaw for f in seen),
            pitch=_avg(f.pitch for f in seen), gaze=_avg(f.gaze for f in seen), drift=_avg(f.drift for f in seen),
            similarity=_avg(f.similarity for f in frames), distance=_avg(f.lbph_distance for f in frames),
            verified=self.verified, objects=_dedupe(objs + [o for f in frames for o in f.objects if o['name'] == 'person']),
            alerts=alerts, seconds=round(self.cfg['WINDOW_SECONDS'], 2), calibrated=self.calib.done,
            movement=movement, high_movement=self.move_windows >= 2, confidence=getattr(self, 'last_confidence', 0.0),
        )

    # ---------------------------------------------------------------- 4. alerts
    def _alerts(self, status, now, objs, extra_people, frames):
        c = self.cfg
        out = []
        for state in ('sleeping', 'distracted', 'absent'):
            if status == state:
                self.since.setdefault(state, now - c['WINDOW_SECONDS'])
            else:
                self.since.pop(state, None)
                self.alerted.discard(state)
        limits = {'sleeping': c['SLEEP_ALERT_SECONDS'], 'distracted': c['DISTRACT_ALERT_SECONDS'], 'absent': c['ABSENT_ALERT_SECONDS']}
        text = {'sleeping': 'appears to be sleeping (eyes closed)', 'distracted': 'has been looking away',
                'absent': 'is not visible on camera'}
        sev = {'sleeping': 'high', 'distracted': 'medium', 'absent': 'medium'}
        for state, started in self.since.items():
            held = now - started
            if held >= limits[state] and state not in self.alerted:
                self.alerted.add(state)
                out.append({'type': state, 'severity': sev[state], 'message': f'Student {text[state]} for {int(held)} s',
                            'detected_objects': []})
        if objs and self._ready('phone_detected', now, 30):
            best = max(objs, key=lambda o: o['confidence'])
            out.append({'type': 'phone_detected', 'severity': 'high' if best['name'] == 'cell phone' else 'medium',
                        'message': f"{best['name'].capitalize()} detected in camera view ({int(best['confidence'] * 100)}%)",
                        'detected_objects': _dedupe(objs)})
        if len(extra_people) * 2 > len(frames) and self._ready('multiple_faces', now, 60):
            out.append({'type': 'multiple_faces', 'severity': 'medium', 'message': 'More than one person in camera view',
                        'detected_objects': []})
        if self.mismatch_windows >= 3 and self._ready('unknown_face', now, 120):
            out.append({'type': 'unknown_face', 'severity': 'high', 'message': 'Face does not match the registered student',
                        'detected_objects': []})
        return out

    def _ready(self, kind, now, cooldown):
        if now < self.cooldown.get(kind, 0):
            return False
        self.cooldown[kind] = now + cooldown
        return True


def _dedupe(objs):
    best = {}
    for o in objs:
        if o['name'] not in best or o['confidence'] > best[o['name']]['confidence']:
            best[o['name']] = o
    return list(best.values())
