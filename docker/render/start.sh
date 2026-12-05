#!/bin/sh
# Render entrypoint: copy the baked model into the writable model store, start the agent
# in the background, and run the API in the foreground on Render's $PORT.
set -eu

mkdir -p "$STATE_DIR" "$EVIDENCE_PATH" "$MODEL_DIR"
if [ ! -f "$MODEL_DIR/active.json" ]; then
  cp -R "$BAKED_MODEL_DIR/." "$MODEL_DIR/"
fi

if [ "${DATA_MODE:-offline}" = "replay" ]; then
  # Replay runs until stopped; restart it if it ever exits.
  ( while true; do
      python -m nvda_market_intelligence.agent || true
      echo "agent exited; restarting in 15 s" >&2
      sleep 15
    done ) &
else
  # Offline mode decides once on the local dataset and exits.
  python -m nvda_market_intelligence.agent &
fi

exec uvicorn --factory nvda_market_intelligence.api.app:create_app \
  --host 0.0.0.0 --port "${PORT:-10000}"
