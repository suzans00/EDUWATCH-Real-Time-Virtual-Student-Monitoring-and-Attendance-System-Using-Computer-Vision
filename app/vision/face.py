"""
Face detection and recognition — report §5.2.2, §6.1.2 (+ planned upgrade §6.2.1).

Detection
  • YuNet (OpenCV DNN, models/face_detection_yunet_2023mar.onnx): fast CNN detector that
    also gives 5 landmarks; works with turned faces and poor light. Used when the model file exists.
  • Haar Cascade (report baseline): fallback when the YuNet file is missing.

Recognition
  • SFace (models/face_recognition_sface_2021dec.onnx): deep 128-d face embeddings
    (~99.4 % on LFW). Each student's embeddings are stored in students.facial_embedding;
    a face matches when cosine similarity >= SFACE_THRESHOLD (0.363).
  • LBPH (report baseline, models/trainer.yml): kept as the report's baseline and as a fallback.
"""
from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

FACE_SIZE = (200, 200)
YUNET_FILE = 'face_detection_yunet_2023mar.onnx'
SFACE_FILE = 'face_recognition_sface_2021dec.onnx'
_cascade = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / 'haarcascade_frontalface_default.xml'))


def decode_jpeg(data: bytes):
    """Bytes from the browser (JPEG/PNG) → BGR image, or None if it isn't an image."""
    if not data:
        return None
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)


def preprocess(bgr):
    """Grayscale + histogram equalisation to balance lighting (report §5.2.2 step 2)."""
    return cv2.equalizeHist(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))


def haar_faces(gray):
    h, w = gray.shape[:2]
    side = max(40, int(min(h, w) * 0.12))
    faces = _cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(side, side))
    return sorted([tuple(int(v) for v in f) for f in faces], key=lambda b: b[2] * b[3], reverse=True)


# kept for older imports / tests
detect_faces = haar_faces


def crop_face(gray, box):
    x, y, w, h = [int(v) for v in box[:4]]
    pad = int(0.08 * w)
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(gray.shape[1], x + w + pad), min(gray.shape[0], y + h + pad)
    if x1 <= x0 or y1 <= y0:
        x0, y0, x1, y1 = 0, 0, gray.shape[1], gray.shape[0]
    return cv2.resize(gray[y0:y1, x0:x1], FACE_SIZE, interpolation=cv2.INTER_AREA)


def cosine(a, b):
    return float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) or 1.0))


class FaceEngine:
    """Shared, thread-safe face models for the whole server."""

    def __init__(self, models_dir: Path, dataset_dir: Path, sface_threshold=0.363, score_threshold=0.75):
        self.models_dir = Path(models_dir)
        self.dataset_dir = Path(dataset_dir)
        self.lbph_path = self.models_dir / 'trainer.yml'
        self.sface_threshold = sface_threshold
        self.score_threshold = score_threshold
        self._lock = threading.RLock()
        self._local = threading.local()          # YuNet / SFace nets are not shared between threads
        self.has_yunet = (self.models_dir / YUNET_FILE).exists()
        self.has_sface = (self.models_dir / SFACE_FILE).exists()
        self._lbph = None
        self.lbph_labels: set[int] = set()
        self.gallery: dict[int, np.ndarray] = {}  # student_id → (N, 128) normalised embeddings
        self.load_lbph()

    # ------------------------------------------------------------------ models per thread
    def _yunet(self):
        d = getattr(self._local, 'yunet', None)
        if d is None and self.has_yunet:
            d = cv2.FaceDetectorYN.create(str(self.models_dir / YUNET_FILE), '', (320, 320), self.score_threshold, 0.3, 50)
            self._local.yunet = d
        return d

    def _sface(self):
        r = getattr(self._local, 'sface', None)
        if r is None and self.has_sface:
            r = cv2.FaceRecognizerSF.create(str(self.models_dir / SFACE_FILE), '')
            self._local.sface = r
        return r

    @property
    def detector_name(self):
        return 'YuNet' if self.has_yunet else 'Haar Cascade'

    # ------------------------------------------------------------------ low light
    DIM_LEVEL = 110          # mean brightness (LAB L, 0-255) below which a frame counts as dim

    @staticmethod
    def brightness(bgr) -> float:
        small = cv2.resize(bgr, (80, 60), interpolation=cv2.INTER_AREA)
        return float(cv2.cvtColor(small, cv2.COLOR_BGR2LAB)[:, :, 0].mean())

    def for_faces(self, bgr):
        """The frame to use for face detection and recognition: dim frames are brightened (gamma towards mid-grey,
        then CLAHE on the lightness only), bright frames are used as they are. Measured on darkened real frames: SFace
        similarity to the registered face rose from 0.445 to 0.788 at brightness 64 and from 0.338 (below the 0.363
        threshold) to 0.573 at 47; no faces appeared in frames without one. In bright frames it slightly lowers the
        similarity, so it is not applied there. Behaviour analysis (Face Mesh) keeps using the original frame."""
        level = self.brightness(bgr)
        if level >= self.DIM_LEVEL:
            return bgr
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        gamma = max(0.35, min(1.0, np.log(0.45) / np.log(max(level, 1.0) / 255.0)))
        lut = (np.linspace(0, 1, 256) ** gamma * 255).astype(np.uint8)
        lab[:, :, 0] = self._clahe().apply(cv2.LUT(lab[:, :, 0], lut))
        return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)

    def detect_prepared(self, bgr):
        """Detect faces on the dim-corrected frame, falling back to the original when the correction finds none
        (in very dark frames brightening can hide a face the original still shows). Returns (rows, image used)."""
        prepared = self.for_faces(bgr)
        rows = self.detect(prepared)
        if not rows and prepared is not bgr:
            return self.detect(bgr), bgr
        return rows, prepared

    def _clahe(self):
        c = getattr(self._local, 'clahe', None)
        if c is None:
            c = self._local.clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        return c

    # ------------------------------------------------------------------ detection
    def detect(self, bgr):
        """
        Faces as rows: [x, y, w, h, 10 landmark coords..., score] (YuNet format), largest first.
        With the Haar fallback the landmark columns are zeros.
        """
        h, w = bgr.shape[:2]
        det = self._yunet()
        if det is not None:
            det.setInputSize((w, h))
            _, faces = det.detect(bgr)
            if faces is None:
                return []
            rows = [f for f in faces if f[2] * f[3] >= 0.004 * w * h]       # ignore tiny faces (posters, background)
            return sorted(rows, key=lambda f: f[2] * f[3], reverse=True)
        rows = []
        for (x, y, fw, fh) in haar_faces(preprocess(bgr)):
            r = np.zeros(15, np.float32)
            r[:4] = (x, y, fw, fh)
            r[14] = 1.0
            rows.append(r)
        return rows

    # ------------------------------------------------------------------ SFace
    def embed(self, bgr, face_row):
        rec = self._sface()
        if rec is None or not np.any(face_row[4:14]):
            return None
        aligned = rec.alignCrop(bgr, face_row)
        feat = rec.feature(aligned).flatten().astype(np.float32)
        n = np.linalg.norm(feat)
        return feat / n if n else None

    def set_gallery(self, student_id, embeddings):
        with self._lock:
            if embeddings is None or len(embeddings) == 0:
                self.gallery.pop(int(student_id), None)
            else:
                self.gallery[int(student_id)] = np.asarray(embeddings, np.float32).reshape(-1, 128)

    def similarity(self, student_id, emb):
        g = self.gallery.get(int(student_id))
        if g is None or emb is None:
            return None
        return float(np.max(g @ emb))

    def identify(self, emb):
        """Best matching registered student (student_id, similarity) or (None, best)."""
        best_id, best = None, -1.0
        with self._lock:
            items = list(self.gallery.items())
        for sid, g in items:
            s = float(np.max(g @ emb))
            if s > best:
                best_id, best = sid, s
        return (best_id, best) if best >= self.sface_threshold else (None, best)

    @staticmethod
    def pack(embeddings) -> bytes:
        return np.asarray(embeddings, np.float32).reshape(-1, 128).tobytes()

    @staticmethod
    def unpack(blob):
        if not blob:
            return None
        return np.frombuffer(blob, np.float32).reshape(-1, 128).copy()

    # ------------------------------------------------------------------ LBPH baseline
    def load_lbph(self):
        with self._lock:
            if self.lbph_path.exists():
                m = cv2.face.LBPHFaceRecognizer_create(radius=1, neighbors=8, grid_x=8, grid_y=8)
                m.read(str(self.lbph_path))
                self._lbph = m
                self.lbph_labels = {int(p.name) for p in self.dataset_dir.iterdir()
                                    if p.is_dir() and p.name.isdigit()} if self.dataset_dir.exists() else set()
            else:
                self._lbph, self.lbph_labels = None, set()

    def train_lbph(self):
        images, labels = [], []
        for folder in sorted(self.dataset_dir.iterdir()) if self.dataset_dir.exists() else []:
            if not (folder.is_dir() and folder.name.isdigit()):
                continue
            for p in sorted(folder.glob('*.png')):
                img = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
                if img is not None:
                    images.append(cv2.resize(img, FACE_SIZE))
                    labels.append(int(folder.name))
        with self._lock:
            if not images:
                if self.lbph_path.exists():
                    self.lbph_path.unlink()
                self._lbph, self.lbph_labels = None, set()
                return 0
            m = cv2.face.LBPHFaceRecognizer_create(radius=1, neighbors=8, grid_x=8, grid_y=8)
            m.train(images, np.array(labels, dtype=np.int32))
            self.models_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.lbph_path.with_name('trainer.tmp.yml')
            m.write(str(tmp))
            tmp.replace(self.lbph_path)
            self._lbph, self.lbph_labels = m, set(labels)
        return len(images)

    def lbph_predict(self, crop):
        with self._lock:
            if self._lbph is None:
                return None, None
            label, dist = self._lbph.predict(crop)
        return int(label), round(float(dist), 2)

    # ------------------------------------------------------------------ registration
    def register(self, student_id, frames, analyzer=None, min_good=12):
        """
        Build a student's face profile from webcam frames:
          SFace embeddings (DB), LBPH crops (dataset/<id>/), and calibration baselines
          (open-eye EAR, natural head yaw/pitch, gaze) measured with MediaPipe.
        """
        crops, embs, metrics = [], [], []
        rejected = {'no_face': 0, 'many_faces': 0, 'bad_image': 0, 'blurry': 0}
        for data in frames:
            img = decode_jpeg(data)
            if img is None:
                rejected['bad_image'] += 1
                continue
            faces, fimg = self.detect_prepared(img)    # same preparation as in class (dim photos brightened)
            if not faces:
                rejected['no_face'] += 1
                continue
            if len(faces) > 1 and faces[1][2] * faces[1][3] > 0.35 * faces[0][2] * faces[0][3]:
                rejected['many_faces'] += 1
                continue
            gray = preprocess(img)
            crop = crop_face(gray, faces[0])
            if cv2.Laplacian(crop, cv2.CV_64F).var() < 15:
                rejected['blurry'] += 1
                continue
            crops.append(crop)
            e = self.embed(fimg, faces[0])
            if e is not None:
                embs.append(e)
            if analyzer is not None:
                m = analyzer.analyze(img)
                if m.faces:
                    metrics.append(m)
        if len(crops) < min_good:
            return {'ok': False, 'usable': len(crops), 'needed': min_good, 'rejected': rejected}

        folder = self.dataset_dir / str(int(student_id))
        if folder.exists():
            for old in folder.glob('*.png'):
                old.unlink()
        folder.mkdir(parents=True, exist_ok=True)
        for i, c in enumerate(crops):
            cv2.imwrite(str(folder / f'{i:03d}.png'), c)
            cv2.imwrite(str(folder / f'{i:03d}_m.png'), cv2.flip(c, 1))
        trained = self.train_lbph()

        if embs:
            embs = _diverse(np.stack(embs), 20)
            self.set_gallery(student_id, embs)
        baseline = {}
        frontal = [m for m in metrics if m.yaw is not None and abs(m.yaw) < 25]
        if len(frontal) >= 5:
            baseline = {
                'ear': round(float(np.percentile([m.ear for m in frontal], 60)), 3),
                'yaw': round(float(np.median([m.yaw for m in frontal])), 2),
                'pitch': round(float(np.median([m.pitch for m in frontal])), 2),
                'gaze': round(float(np.median([m.gaze for m in frontal if m.gaze is not None] or [0.0])), 3),
            }
        return {'ok': True, 'saved': len(crops) * 2, 'usable': len(crops), 'trained_images': trained,
                'embeddings': embs if len(embs) else None, 'baseline': baseline, 'rejected': rejected}

    def remove(self, student_id):
        folder = self.dataset_dir / str(int(student_id))
        if folder.exists():
            for f in folder.glob('*'):
                f.unlink()
            folder.rmdir()
        self.set_gallery(student_id, None)
        self.train_lbph()


def _diverse(embs, k):
    """Keep up to k embeddings that are spread out (farthest-point sampling)."""
    if len(embs) <= k:
        return embs
    chosen = [0]
    d = 1 - embs @ embs[0]
    for _ in range(k - 1):
        i = int(np.argmax(d))
        chosen.append(i)
        d = np.minimum(d, 1 - embs @ embs[i])
    return embs[chosen]
