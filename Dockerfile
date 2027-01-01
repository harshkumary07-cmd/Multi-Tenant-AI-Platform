# Linux amd64 single worker. No GPU runtime or runtime model downloads.
FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim-trixie@sha256:460ebf263e489b10d56154d7e3f4380623a3dbbb28c1c71d49a0a9766864801d AS base
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 ANONYMIZED_TELEMETRY=False
FROM base AS builder
RUN apt-get update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-linux.lock ./
RUN --mount=type=cache,target=/root/.cache/pip python -m venv /opt/venv && \
    pip install --no-compile pip==26.3.1 && pip install --no-compile -r requirements-linux.lock -r requirements.txt && pip check
RUN python -c "from huggingface_hub import snapshot_download; snapshot_download('sentence-transformers/all-MiniLM-L6-v2',revision='1110a243fdf4706b3f48f1d95db1a4f5529b4d41',allow_patterns=['*.json','vocab.txt','model.safetensors'],ignore_patterns=['onnx/*','openvino/*'])" && \
    echo 1110a243fdf4706b3f48f1d95db1a4f5529b4d41 | tr -d '\n' > /tmp/ref && \
    d=/root/.cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2 && mkdir -p "$d/refs" && cp /tmp/ref "$d/refs/main"

FROM base AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends curl tesseract-ocr tesseract-ocr-eng && \
    rm -rf /var/lib/apt/lists/* && groupadd --system appgroup && useradd --system --gid appgroup --create-home appuser
ENV HOME=/home/appuser HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder --chown=appuser:appgroup /root/.cache/huggingface/hub /home/appuser/.cache/huggingface/hub
WORKDIR /app
RUN mkdir -p data uploads && chown appuser:appgroup data uploads && chmod 700 data uploads
USER appuser
RUN python -c "from sentence_transformers import SentenceTransformer; assert SentenceTransformer('all-MiniLM-L6-v2').encode('health').shape==(384,)"
COPY --from=web /web/dist frontend/dist
COPY app/ app/
COPY scripts/ scripts/
USER root
RUN sed -i 's/\r$//' scripts/healthcheck.sh
USER appuser
COPY main.py .
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=9s --start-period=60s --retries=3 CMD bash scripts/healthcheck.sh
CMD ["uvicorn","main:app","--host","0.0.0.0","--port","8000","--no-proxy-headers","--no-access-log","--timeout-graceful-shutdown","135"]
