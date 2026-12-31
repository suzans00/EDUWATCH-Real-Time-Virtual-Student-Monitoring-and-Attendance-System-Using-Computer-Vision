"""
Classroom camera mode — one device films a real classroom and EDUWatch analyses everyone in it.

Pipeline for every room frame (about 1 per second):
  1. YOLOv8 finds people (and phones, books, laptops).            → total students detected
  2. A simple IoU tracker keeps the same track number for the same person across frames.
  3. For each person, YuNet looks for a face in the upper part of the box:
       • face frontal (nose centred between the eyes)  → attentive
       • face turned away, or a phone in the person's box → potentially distracted
       • no face visible (back of head, too small, blocked) → unknown / unclassified
  4. Every WINDOW_SECONDS the frames of each track are combined by majority vote; a new
     'distracted' state must last two windows (hysteresis) — one frame is never enough evidence.
  5. SFace compares visible faces with the team's registered students, so a track can be linked
     to a student (several matching frames are needed before the link is made).

Movement: centre displacement relative to the person's box height. Sustained high movement is
reported separately and is not by itself counted as distraction (normal classroom movement).
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field

import cv2
import numpy as np

from .face import decode_jpeg
from .objects import DISTRACTORS

ROOM_STATES = ('attentive', 'distracted', 'unknown')


def iou(a, b):
    ax0, ay0, aw, ah = a
    bx0, by0, bw, bh = b
    ix = max(0.0, min(ax0 + aw, bx0 + bw) - max(ax0, bx0))
    iy = max(0.0, min(ay0 + ah, by0 + bh) - max(ay0, by0))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def head_turn_ratio(face_row):
    """Nose offset from the eye midpoint divided by the eye distance (YuNet landmarks). 0 = frontal."""
    rx, ry, lx, ly, nx, ny = (float(v) for v in face_row[4:10])
    eye_dist = abs(lx - rx)
    if eye_dist < 1:
        return None
    return (nx - (rx + lx) / 2) / eye_dist


@dataclass
class Track:
    track_id: int
    box: list
    conf: float
    misses: int = 0
    frames: list = field(default_factory=list)       # per-frame observations inside the current window
    reported: str | None = None
    pending: str | None = None
    pending_n: int = 0
    votes: Counter = field(default_factory=Counter)
    student_id: int | None = None
    similarity: float | None = None
    centre: tuple | None = None
    move_windows: int = 0
    seen_frames: int = 0


@dataclass
class RoomWindow:
    detected: int
    attentive: int
    distracted: int
    unknown: int
    confidence: float
    tracks: list
    objects: dict
    seconds: float


class RoomMonitor:
    def __init__(self, cfg: dict, faces=None, detector=None, candidates=None):
        self.cfg = cfg
        self.faces = faces
        self.detector = detector
        self.candidates = set(int(c) for c in (candidates or ()))
        self.tracks: dict[int, Track] = {}
        self.next_id = 1
        self.window_start = None
        self.frame_no = 0
        self.last_boxes = []
        self.size = (0, 0)
        self.objects_window = Counter()

    # ------------------------------------------------------------------ public
    def process(self, data: bytes, ts: float | None = None) -> RoomWindow | None:
        ts = time.time() if ts is None else ts
        bgr = decode_jpeg(data)
        if bgr is None:
            return None
        if bgr.shape[1] > 1280:
            s = 1280 / bgr.shape[1]
            bgr = cv2.resize(bgr, (1280, int(bgr.shape[0] * s)))
        return self.add_frame(bgr, ts)

    def add_frame(self, bgr, ts: float) -> RoomWindow | None:
        self.size = (bgr.shape[1], bgr.shape[0])
        self.observe(bgr)
        if self.window_start is None:
            self.window_start = ts
        if ts - self.window_start >= self.cfg['WINDOW_SECONDS'] - 1e-6:
            res = self.decide()
            self.window_start = ts
            return res
        return None

    # ------------------------------------------------------------------ per frame
    def _people(self, bgr):
        dets = []
        if self.detector is not None and self.detector.ready and self.cfg.get('YOLO_ENABLED', True):
            dets = self.detector.detect(bgr, conf=self.cfg.get('ROOM_CONFIDENCE', 0.4),
                                        class_conf={'cell phone': self.cfg.get('YOLO_PHONE_CONFIDENCE', 0.35)})
        persons = [d for d in dets if d['name'] == 'person']
        others = [d for d in dets if d['name'] in DISTRACTORS]
        if not persons and self.faces is not None and not (self.detector is not None and self.detector.ready):
            # Without YOLO, every detected face stands for one person (body box estimated from the face).
            h, w = bgr.shape[:2]
            for r in self.faces.detect(bgr):
                x, y, fw, fh = (float(v) for v in r[:4])
                bx, by = max(0.0, x - fw), max(0.0, y - fh * 0.5)
                persons.append({'name': 'person', 'confidence': round(float(r[14]), 2),
                                'bbox': [int(bx), int(by), int(min(w - bx, fw * 3)), int(min(h - by, fh * 4))]})
        return persons, others

    def _match(self, persons):
        pairs = []
        for tid, t in self.tracks.items():
            for j, p in enumerate(persons):
                v = iou(t.box, p['bbox'])
                if v >= 0.3:
                    pairs.append((v, tid, j))
        pairs.sort(reverse=True)
        used_t, used_p, matched = set(), set(), {}
        for _, tid, j in pairs:
            if tid in used_t or j in used_p:
                continue
            used_t.add(tid)
            used_p.add(j)
            matched[j] = tid
        for j, p in enumerate(persons):
            if j not in matched:
                tid = self.next_id
                self.next_id += 1
                self.tracks[tid] = Track(tid, list(p['bbox']), p['confidence'])
                matched[j] = tid
        for tid, t in list(self.tracks.items()):
            if tid not in matched.values():
                t.misses += 1
                if t.misses > 3:
                    del self.tracks[tid]
        return matched

    def _face_in(self, bgr, box):
        """Largest face in the upper part of a person box, in full-frame coordinates."""
        if self.faces is None:
            return None, None
        h, w = bgr.shape[:2]
        x, y, bw, bh = box
        x0, y0 = int(max(0, x - bw * 0.1)), int(max(0, y - bh * 0.05))
        x1, y1 = int(min(w, x + bw * 1.1)), int(min(h, y + bh * 0.6))
        crop = bgr[y0:y1, x0:x1]
        if crop.size == 0 or crop.shape[0] < 24 or crop.shape[1] < 24:
            return None, None
        scale = 1.0
        if crop.shape[0] < 160:
            scale = 160 / crop.shape[0]
            crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
        rows, crop = self.faces.detect_prepared(crop)    # dim classroom: brighten the person crop (with fallback)
        if not rows:
            return None, None
        return rows[0], crop

    def observe(self, bgr):
        self.frame_no += 1
        persons, others = self._people(bgr)
        for o in others:
            self.objects_window[o['name']] += 1
        matched = self._match(persons)
        boxes = []
        for j, tid in matched.items():
            p, t = persons[j], self.tracks[tid]
            t.box, t.conf, t.misses = list(p['bbox']), p['confidence'], 0
            t.seen_frames += 1
            x, y, bw, bh = t.box
            centre = (x + bw / 2, y + bh / 2)
            movement = None
            if t.centre is not None and bh > 0:
                movement = round(float(np.hypot(centre[0] - t.centre[0], centre[1] - t.centre[1])) / bh * 100, 2)
            t.centre = centre
            phone = any(o['name'] == 'cell phone' and x <= o['bbox'][0] + o['bbox'][2] / 2 <= x + bw
                        and y <= o['bbox'][1] + o['bbox'][3] / 2 <= y + bh for o in others)
            row, crop = self._face_in(bgr, t.box)
            ratio = head_turn_ratio(row) if row is not None else None
            if phone:
                state = 'distracted'
            elif row is None or ratio is None:
                state = 'unknown'
            elif abs(ratio) > self.cfg.get('ROOM_YAW_RATIO', 0.35):
                state = 'distracted'
            else:
                state = 'attentive'
            # identity: try every 3rd frame of a track until it is linked to a student
            if row is not None and t.student_id is None and self.candidates and t.seen_frames % 3 == 1:
                emb = self.faces.embed(crop, row)
                if emb is not None:
                    best_id, best = None, -1.0
                    for sid in self.candidates:
                        s = self.faces.similarity(sid, emb)
                        if s is not None and s > best:
                            best_id, best = sid, s
                    if best_id is not None and best >= self.cfg.get('SFACE_THRESHOLD', 0.363):
                        t.votes[best_id] += 1
                        t.similarity = round(best, 3)
                        sid, n = t.votes.most_common(1)[0]
                        if n >= 2 and sid not in {o.student_id for o in self.tracks.values() if o is not t}:
                            t.student_id = sid
            t.frames.append({'state': state, 'conf': p['confidence'], 'movement': movement, 'phone': phone})
            boxes.append({'track': tid, 'box': t.box, 'state': state, 'studentId': t.student_id})
        self.last_boxes = boxes

    # ------------------------------------------------------------------ per window
    def decide(self) -> RoomWindow:
        tracks_out, counts, confs = [], Counter(), []
        need = max(1, int(self.cfg.get('CONFIRM_WINDOWS', 2)))
        for tid, t in self.tracks.items():
            if not t.frames:
                continue
            votes = Counter(f['state'] for f in t.frames)
            raw, n = votes.most_common(1)[0]
            share = n / len(t.frames)
            if t.reported is None or raw != 'distracted':
                t.reported, t.pending, t.pending_n = raw, None, 0
            elif raw != t.reported:
                t.pending_n = t.pending_n + 1 if t.pending == raw else 1
                t.pending = raw
                if t.pending_n >= need:
                    t.reported, t.pending, t.pending_n = raw, None, 0
            moves = [f['movement'] for f in t.frames if f['movement'] is not None]
            movement = round(float(sum(moves) / len(moves)), 2) if moves else None
            t.move_windows = t.move_windows + 1 if movement is not None and movement > 15 else 0
            conf = round(float(np.mean([f['conf'] for f in t.frames])) * share, 2)
            confs.append(conf)
            counts[t.reported] += 1
            tracks_out.append({'track': tid, 'studentId': t.student_id, 'similarity': t.similarity, 'state': t.reported,
                               'rawState': raw, 'confidence': conf, 'movement': movement,
                               'highMovement': t.move_windows >= 2, 'phone': any(f['phone'] for f in t.frames)})
            t.frames = []
        objects = dict(self.objects_window)
        self.objects_window = Counter()
        return RoomWindow(detected=len(tracks_out), attentive=counts['attentive'], distracted=counts['distracted'],
                          unknown=counts['unknown'], confidence=round(float(np.mean(confs)), 2) if confs else 0.0,
                          tracks=tracks_out, objects=objects, seconds=float(self.cfg['WINDOW_SECONDS']))
