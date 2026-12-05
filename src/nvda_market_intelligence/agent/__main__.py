"""Run the agent: ``python -m nvda_market_intelligence.agent``.

Reads the same environment as the API (README contract) plus STATE_DIR, MODEL_DIR and
HTTP_TIMEOUT_SECONDS. Offline mode decides once on DATASET_PATH and exits.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
from pathlib import Path

from nvda_market_intelligence.agent.loop import Agent
from nvda_market_intelligence.config import ConfigError, Settings


def main() -> int:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)  # noqa: T201
        return 2
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    agent = Agent(
        settings,
        state_dir=Path(os.environ.get("STATE_DIR", "/state")),
        model_dir=Path(os.environ.get("MODEL_DIR", "/models")),
        http_timeout=float(os.environ.get("HTTP_TIMEOUT_SECONDS", "10")),
    )
    signal.signal(signal.SIGTERM, lambda *_: agent.stop_event.set())
    try:
        if settings.is_replay:
            agent.run_replay()
        else:
            decision = agent.run_offline()
            logging.getLogger(__name__).info(
                "offline decision: %s %s", decision.envelope.status, decision.envelope.reason_code
            )
    finally:
        agent.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
