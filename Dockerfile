# ── Stage 1: build the React SPA ─────────────────────────────────────────────
FROM node:22-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build   # → /build/dist (served at / by web/app.py)

# ── Stage 2: Python runtime ──────────────────────────────────────────────────
FROM python:3.12
WORKDIR /app

# unrar-free/unar back rarfile's .cbr reads (cbr→cbz conversion).
RUN apt-get update && apt-get -y upgrade \
    && apt-get -y install --no-install-recommends unrar-free unar \
    && rm -rf /var/lib/apt/lists/*

# Dependencies before the source, so a code-only change reuses this layer.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
COPY --from=frontend /build/dist ./frontend/dist

# logs/ and comics/ are bind-mounted in compose; create them for bare runs.
RUN mkdir -p logs comics cache

EXPOSE 8000
CMD ["python", "entrypoint.py"]
