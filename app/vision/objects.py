"""
Object / distraction detection with YOLOv8 — report §5.2.3, §6.1.7.

EDUWatch ships models/yolov8n.onnx (YOLOv8n exported to ONNX) and runs it with OpenCV's DNN
module, so no PyTorch is needed and detection works on any laptop or server CPU.
If the ONNX file is missing but Ultralytics is installed, the .pt model is used instead.

Each detection: {'name': 'cell phone', 'confidence': 0.91, 'bbox': [x, y, w, h]}.
The confidence threshold is configurable (YOLO_CONFIDENCE, or per team in the Control center).
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

COCO = ('person', 'bicycle', 'car', 'motorcycle', 'airplane', 'bus', 'train', 'truck', 'boat', 'traffic light',
        'fire hydrant', 'stop sign', 'parking meter', 'bench', 'bird', 'cat', 'dog', 'horse', 'sheep', 'cow',
        'elephant', 'bear', 'zebra', 'giraffe', 'backpack', 'umbrella', 'handbag', 'tie', 'suitcase', 'frisbee',
        'skis', 'snowboard', 'sports ball', 'kite', 'baseball bat', 'baseball glove', 'skateboard', 'surfboard',
        'tennis racket', 'bottle', 'wine glass', 'cup', 'fork', 'knife', 'spoon', 'bowl', 'banana', 'apple',
        'sandwich', 'orange', 'broccoli', 'carrot', 'hot dog', 'pizza', 'donut', 'cake', 'chair', 'couch',
        'potted plant', 'bed', 'dining table', 'toilet', 'tv', 'laptop', 'mouse', 'remote', 'keyboard',
        'cell phone', 'microwave', 'oven', 'toaster', 'sink', 'refrigerator', 'book', 'clock', 'vase',
        'scissors', 'teddy bear', 'hair drier', 'toothbrush')

# COCO classes that matter in a class: phones, books, laptops and people
WATCH = {'cell phone', 'book', 'laptop', 'person'}
DISTRACTORS = {'cell phone', 'book', 'laptop'}


class ObjectDetector:
    """YOLOv8 detector. Thread-safe: every worker thread gets its own network instance."""

    def __init__(self, model_name: str, models_dir: Path, conf: float = 0.45, iou: float = 0.45, size: int = 640):
        self.conf, self.iou, self.size = float(conf), float(iou), int(size)
        self.reason = ''
        self.backend = None
        self._onnx = None
        self._ul = None
        self._local = threading.local()
        models_dir = Path(models_dir)
        onnx = models_dir / (Path(model_name).stem + '.onnx')
        if not onnx.exists():                                    # fall back to whichever shipped model is present
            for alt in ('yolov8s.onnx', 'yolov8n.onnx'):
                if (models_dir / alt).exists():
                    onnx = models_dir / alt
                    break
        self.model_name = onnx.stem
        if onnx.exists():
            try:
                cv2.dnn.readNetFromONNX(str(onnx))         # validate once at start-up
                self._onnx, self.backend = str(onnx), 'onnx'
                log.info('YOLOv8 object detection: %s (OpenCV DNN)', onnx.name)
                return
            except cv2.error as exc:
                self.reason = f'could not load {onnx.name}: {exc}'
                log.warning('YOLOv8 ONNX model failed to load: %s', exc)
        try:
            from ultralytics import YOLO  # noqa: WPS433 (optional dependency)
            pt = models_dir / model_name
            self._ul = YOLO(str(pt) if pt.exists() else model_name)
            self.backend = 'ultralytics'
            log.info('YOLOv8 object detection: %s (Ultralytics)', model_name)
        except Exception as exc:  # noqa: BLE001 — missing package or offline download
            self.reason = self.reason or f'models/{onnx.name} not found and Ultralytics not installed ({exc.__class__.__name__})'
            log.info('YOLOv8 object detection disabled: %s', self.reason)

    @property
    def ready(self) -> bool:
        return self.backend is not None

    def _net(self):
        net = getattr(self._local, 'net', None)
        if net is None:
            net = self._local.net = cv2.dnn.readNetFromONNX(self._onnx)
        return net

    def detect(self, bgr, conf: float | None = None, classes=WATCH, class_conf: dict | None = None) -> list[dict]:
        """Detect objects of the given classes (default: people, phones, books, laptops).
        class_conf gives some classes their own threshold, e.g. {'cell phone': 0.35}."""
        conf = self.conf if conf is None else float(conf)
        if class_conf:
            low = min([conf] + [float(v) for v in class_conf.values()])
            found = self.detect(bgr, conf=low, classes=classes)
            return [o for o in found if o['confidence'] >= float(class_conf.get(o['name'], conf))]
        if self.backend == 'onnx':
            return self._detect_onnx(bgr, conf, classes)
        if self.backend == 'ultralytics':
            res = self._ul.predict(bgr, imgsz=self.size, conf=conf, verbose=False)[0]
            out = []
            for b in res.boxes:
                name = res.names[int(b.cls)]
                if classes and name not in classes:
                    continue
                x0, y0, x1, y1 = (float(v) for v in b.xyxy[0])
                out.append({'name': name, 'confidence': round(float(b.conf), 2),
                            'bbox': [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]})
            return out
        return []

    def _detect_onnx(self, bgr, conf, classes):
        h, w = bgr.shape[:2]
        s = self.size
        scale = min(s / w, s / h)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        canvas = np.full((s, s, 3), 114, np.uint8)              # letterbox, like Ultralytics
        dx, dy = (s - nw) // 2, (s - nh) // 2
        canvas[dy:dy + nh, dx:dx + nw] = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        blob = cv2.dnn.blobFromImage(canvas, 1 / 255.0, (s, s), swapRB=True, crop=False)
        net = self._net()
        net.setInput(blob)
        pred = net.forward()[0].T                                # (8400, 84): cx, cy, w, h, 80 class scores
        scores = pred[:, 4:]
        cls = scores.argmax(axis=1)
        best = scores[np.arange(len(cls)), cls]
        keep = best >= conf
        if not keep.any():
            return []
        pred, cls, best = pred[keep], cls[keep], best[keep]
        boxes = []
        for cx, cy, bw, bh in pred[:, :4]:
            x0 = (cx - bw / 2 - dx) / scale
            y0 = (cy - bh / 2 - dy) / scale
            boxes.append([float(x0), float(y0), float(bw / scale), float(bh / scale)])
        out = []
        for c in np.unique(cls):                                  # per-class non-maximum suppression
            idx = np.where(cls == c)[0]
            name = COCO[int(c)]
            if classes and name not in classes:
                continue
            kept = cv2.dnn.NMSBoxes([boxes[i] for i in idx], [float(best[i]) for i in idx], conf, self.iou)
            for k in np.array(kept).flatten():
                i = idx[int(k)]
                x, y, bw, bh = boxes[i]
                x, y = max(0.0, x), max(0.0, y)
                bw, bh = min(bw, w - x), min(bh, h - y)
                out.append({'name': name, 'confidence': round(float(best[i]), 2),
                            'bbox': [int(x), int(y), int(bw), int(bh)]})
        out.sort(key=lambda o: -o['confidence'])
        return out
