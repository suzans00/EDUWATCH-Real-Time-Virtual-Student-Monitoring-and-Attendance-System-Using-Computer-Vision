# EDUWatch — production image (Flask + Socket.IO + OpenCV/MediaPipe + YOLOv8 ONNX, CPU only)
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN useradd --system --uid 10001 --home /app eduwatch \
 && mkdir -p dataset uploads reports recordings logs backups certs \
 && chown -R eduwatch:eduwatch /app
USER eduwatch

ENV HOST=0.0.0.0 PORT=5000 HTTPS_PORT=5443
EXPOSE 5000 5443
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=4)"
CMD ["python", "run.py"]
