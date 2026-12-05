# Render free-plan image: the API and the agent in one container, with the model trained
# at build time. The free plan has no persistent disk, so state lives in the container and
# resets on every restart or deploy; a ready model is baked in so each start is usable.
# Build context is the repository root (render.yaml).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# DVC object of data/processed/nvda.csv (dvc.lock md5) and the commit of tag data-v2.
ARG DATA_MD5=42b763422347afac23e5491c4f9b03a7
ARG DATA_SHA256=7d6111d0d9ec78b6b310038e1a65dd78ac76769dde5d3c96e46cdef531e17d48
ARG DATA_DVC_REV=313f5400d9a9519afec58c3cb8e935092da6cc7b
# Render passes the deployed commit as a build argument.
ARG RENDER_GIT_COMMIT=unknown

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    DATASET_PATH=/data/nvda.csv \
    STATE_DIR=/var/lib/nvda/state \
    MODEL_DIR=/var/lib/nvda/models \
    EVIDENCE_PATH=/var/lib/nvda/evidence \
    BAKED_MODEL_DIR=/opt/nvda/models

COPY docker/app/requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes --no-deps -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /data /var/lib/nvda /opt/nvda && chown app:app /var/lib/nvda

# The dataset comes from the committed in-repo DVC remote, verified against its hash.
COPY dvc-remote/files/md5/42/b763422347afac23e5491c4f9b03a7 /data/nvda.csv
RUN echo "${DATA_SHA256}  /data/nvda.csv" | sha256sum -c -

WORKDIR /app
COPY src/ /app/src/
COPY docker/render/start.sh /app/start.sh

# Train and activate the model at build time (local file MLflow store, discarded after).
RUN GIT_SHA="${RENDER_GIT_COMMIT}" MLFLOW_ALLOW_FILE_STORE=true python -m nvda_market_intelligence.lifecycle.train \
      --data /data/nvda.csv --data-version data-v2 --dvc-rev "${DATA_DVC_REV}" \
      --model-dir "${BAKED_MODEL_DIR}" --tracking-uri "file:///tmp/mlruns" \
    && rm -rf /tmp/mlruns && chmod -R a+rX /opt/nvda

USER app
EXPOSE 10000
CMD ["sh", "/app/start.sh"]
