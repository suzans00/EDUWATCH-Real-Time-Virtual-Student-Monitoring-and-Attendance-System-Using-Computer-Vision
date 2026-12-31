"""
Behavioural analysis with MediaPipe Face Mesh (468 landmarks + 10 iris points) — report §5.2.4, §6.1.3.

Per frame it measures:
  • EAR  Eye Aspect Ratio  (eye closure → drowsiness / sleeping)
  • MAR  Mouth Aspect Ratio (yawning)
  • head pose yaw / pitch / roll from the 3-D landmarks
  • gaze: where the irises sit between the eye corners (eyes looking away while the head is still)
  • horizontal drift of the face from the camera axis (% of frame width; 25 % rule)
  • number of faces (a second person in frame)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import mediapipe as mp
import numpy as np

LEFT_EYE = [362, 385, 387, 263, 373, 380]     # subject's left eye (image right)
RIGHT_EYE = [33, 160, 158, 133, 153, 144]     # subject's right eye (image left)
MOUTH = (61, 291, 13, 14)                     # corners, upper lip, lower lip
RIGHT_IRIS, LEFT_IRIS = 468, 473              # iris centres (refine_landmarks=True)
FOREHEAD, CHIN, EYE_R_OUT, EYE_L_OUT = 10, 152, 33, 263


@dataclass
class FaceMetrics:
    faces: int = 0
    ear: float | None = None
    mar: float | None = None
    yaw: float | None = None
    pitch: float | None = None
    roll: float | None = None
    gaze: float | None = None                 # -1 (looking to image left) … +1 (image right)
    drift: float | None = None                # % of frame width from the centre line
    box: list[int] | None = None
    boxes: list[list[int]] = field(default_factory=list)


def eye_aspect_ratio(pts) -> float:
    """EAR = (|p2-p6| + |p3-p5|) / (2 |p1-p4|)   (Soukupová & Čech, 2016)."""
    p1, p2, p3, p4, p5, p6 = pts
    horizontal = np.linalg.norm(p1 - p4)
    if horizontal < 1e-6:
        return 0.0
    return float((np.linalg.norm(p2 - p6) + np.linalg.norm(p3 - p5)) / (2.0 * horizontal))


def mouth_aspect_ratio(lm) -> float:
    l, r, top, bottom = (lm[i] for i in MOUTH)
    width = np.linalg.norm(l - r)
    return float(np.linalg.norm(top - bottom) / width) if width > 1e-6 else 0.0


def head_pose(lm3) -> tuple[float, float, float]:
    """Yaw / pitch / roll (degrees) from the face's own 3-D axes. +yaw = turned to image right, +pitch = looking down."""
    x_axis = lm3[EYE_L_OUT] - lm3[EYE_R_OUT]
    x_axis = x_axis / (np.linalg.norm(x_axis) or 1.0)
    down = lm3[CHIN] - lm3[FOREHEAD]
    down = down - x_axis * np.dot(down, x_axis)
    down = down / (np.linalg.norm(down) or 1.0)
    fwd = np.cross(x_axis, down)
    yaw = math.degrees(math.atan2(fwd[0], fwd[2]))
    pitch = math.degrees(math.atan2(-fwd[1], math.hypot(fwd[0], fwd[2])))
    roll = math.degrees(math.atan2(x_axis[1], x_axis[0]))
    return round(yaw, 2), round(pitch, 2), round(roll, 2)


def gaze_offset(lm) -> float | None:
    """Average horizontal iris position between the eye corners, mapped to -1 … +1."""
    if len(lm) <= LEFT_IRIS:
        return None
    vals = []
    for iris, a, b in ((RIGHT_IRIS, 33, 133), (LEFT_IRIS, 362, 263)):
        x0, x1 = sorted((lm[a][0], lm[b][0]))
        if x1 - x0 < 1e-6:
            continue
        vals.append(((lm[iris][0] - x0) / (x1 - x0) - 0.5) * 2.0)
    return round(float(np.mean(vals)), 3) if vals else None


class BehaviorAnalyzer:
    """One instance per student stream (MediaPipe tracks faces between frames)."""

    def __init__(self, static: bool = False):
        self.mesh = mp.solutions.face_mesh.FaceMesh(
            static_image_mode=static, max_num_faces=3, refine_landmarks=True,
            min_detection_confidence=0.5, min_tracking_confidence=0.5)

    def close(self) -> None:
        self.mesh.close()

    def analyze(self, bgr) -> FaceMetrics:
        h, w = bgr.shape[:2]
        res = self.mesh.process(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        if not res.multi_face_landmarks:
            return FaceMetrics()
        faces = []
        for f in res.multi_face_landmarks:
            lm3 = np.array([(p.x * w, p.y * h, p.z * w) for p in f.landmark], dtype=np.float64)
            x0, y0 = lm3[:468, :2].min(axis=0)
            x1, y1 = lm3[:468, :2].max(axis=0)
            faces.append((lm3, [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]))
        faces.sort(key=lambda t: t[1][2] * t[1][3], reverse=True)          # largest face = the student
        main_area = faces[0][1][2] * faces[0][1][3]
        faces = [f for f in faces if f[1][2] * f[1][3] >= 0.25 * main_area]
        lm3, box = faces[0]
        lm = lm3[:, :2]
        m = FaceMetrics(faces=len(faces), box=box, boxes=[b for _, b in faces])
        m.ear = round((eye_aspect_ratio(lm[LEFT_EYE]) + eye_aspect_ratio(lm[RIGHT_EYE])) / 2.0, 3)
        m.mar = round(mouth_aspect_ratio(lm), 3)
        m.yaw, m.pitch, m.roll = head_pose(lm3)
        m.gaze = gaze_offset(lm)
        cx = box[0] + box[2] / 2.0
        m.drift = round(abs(cx - w / 2.0) / w * 100.0, 1)
        return m
