#!/bin/sh
# Build the backend URI from the Compose secret at runtime, so the database
# password never appears in compose.yaml, the image, or `docker inspect`.
set -eu
PW_FILE="${POSTGRES_PASSWORD_FILE:-/run/secrets/postgres_password}"
[ -r "$PW_FILE" ] || { echo "postgres password secret not readable" >&2; exit 1; }
PW="$(cat "$PW_FILE")"
export MLFLOW_BACKEND_STORE_URI="postgresql+psycopg2://${POSTGRES_USER}:${PW}@${POSTGRES_HOST}:5432/${MLFLOW_DB}"
unset PW
exec mlflow server \
  --host 0.0.0.0 --port 5000 \
  --serve-artifacts --artifacts-destination /mlartifacts \
  --workers 1
