# Vendor onboarding: one image that runs the whole app (API + interface) on any machine with Docker.
#
#   docker build -t vendor-onboarding .
#   docker run -p 8000:8000 vendor-onboarding
#
# Then open http://localhost:8000. See README, "Run it with Docker", for the LLM key and Postgres.

# ---- 1. build the interface
FROM node:22.17.0-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# Public policy identity, embedded in the frontend bundle. Never pass secrets here.
ARG VITE_POLICY_OPERATOR=Zamp.ai
ARG VITE_POLICY_CONTACT_EMAIL
ARG VITE_POLICY_ADDRESS
ARG VITE_POLICY_COUNTRY
ARG VITE_POLICY_RETENTION_NOTICE
RUN npm run build

# ---- 2. the app (Ubuntu 24.04 LTS: Python 3.12 and Tesseract 5 from its own packages, amd64 and arm64)
FROM ubuntu:24.04
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEBIAN_FRONTEND=noninteractive \
    VO_VAR_DIR=/data \
    FORWARDED_ALLOW_IPS=127.0.0.1 \
    PATH=/opt/venv/bin:$PATH

# Tesseract reads scans locally (local-first reading); libgomp is needed by LightGBM.
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv tesseract-ocr libgomp1 ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/venv

WORKDIR /app/backend
COPY backend/requirements.txt backend/requirements-ml.txt backend/requirements-prod.txt ./
# Core app, the LightGBM challenger, and the production stores (Postgres, S3, DuckDB).
# RapidOCR (a second, much larger OCR engine) and the test-only S3 mock are left out.
RUN pip install -r requirements.txt \
 && grep -E '^(numpy|lightgbm)==' requirements-ml.txt | xargs pip install \
 && grep -E '^(psycopg|boto3|duckdb)' requirements-prod.txt | xargs pip install

COPY backend/ ./
COPY --from=ui /ui/dist /app/frontend/dist
COPY deploy/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
 && chmod +x /usr/local/bin/docker-entrypoint.sh \
 && useradd --create-home --uid 10001 app \
 && mkdir -p /data && chown app:app /data
USER app
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"

ENTRYPOINT ["docker-entrypoint.sh"]
# Behind a reverse proxy, set FORWARDED_ALLOW_IPS to the proxy's address, so sign-up and sign-in limits count
# the visitor's address (X-Forwarded-For) and not the proxy's. Never "*" while port 8000 is reachable directly.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"$FORWARDED_ALLOW_IPS\""]
