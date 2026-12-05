# Application image: student API now; agent and trainer entrypoints from later gates.
# Build context is the repository root (see compose.yaml).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

# Runtime dependencies only, exported from uv.lock with hashes (no dvc, no dev tools).
COPY docker/app/requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes --no-deps -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /state /models /evidence /data && chown app:app /state /evidence

ARG GIT_SHA=unknown
ENV GIT_SHA=${GIT_SHA}
LABEL org.opencontainers.image.source="https://github.com/Rayaan-Raza/nvda-23I-0535" \
      org.opencontainers.image.revision="${GIT_SHA}"

WORKDIR /app
COPY src/ /app/src/
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=6 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
CMD ["uvicorn", "--factory", "nvda_market_intelligence.api.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
