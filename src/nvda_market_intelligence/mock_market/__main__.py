"""Run the mock market API locally: ``python -m nvda_market_intelligence.mock_market``.

The token comes from ``--token`` or the ``MOCK_MARKET_TOKEN`` environment variable.
Admin routes under /mock have no auth, so keep the default 127.0.0.1 bind.
"""

from __future__ import annotations

import argparse
import logging
import os
import threading
from pathlib import Path

import uvicorn

from nvda_market_intelligence.mock_market.server import (
    MockConfig,
    MockError,
    MockMarket,
    create_mock_app,
)

log = logging.getLogger("mock_market")


def _auto_advance(market: MockMarket, every: float, stop: threading.Event) -> None:
    """Open a new event every ``every`` seconds; finish when no event can be opened."""
    while not stop.wait(every):
        try:
            if market.can_open():
                session = market.open_event()  # opening a new event supersedes the old one
                log.info("opened %s as_of=%s", session["event_id"], session["as_of"])
            else:
                session = market.finish()
                log.info("finished as_of=%s", session["as_of"])
                return
        except MockError as exc:
            log.warning("auto-advance stopped: %s", exc.message)
            return


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local mock of the instructor market API")
    parser.add_argument("--data", type=Path, default=Path("data/processed/nvda.csv"))
    parser.add_argument("--token", default=None, help="bearer token (or MOCK_MARKET_TOKEN)")
    parser.add_argument("--roll-no", required=True)
    parser.add_argument("--session-id", default="mock-session")
    parser.add_argument("--warmup-rows", type=int, default=300)
    parser.add_argument("--event-seconds", type=float, default=90.0)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument(
        "--auto-advance-seconds",
        type=float,
        default=None,
        help="open a new event every N seconds while bars remain, then finish",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _parser()
    args = parser.parse_args(argv)
    token = args.token or os.environ.get("MOCK_MARKET_TOKEN")
    if not token:
        parser.error("a token is required: pass --token or set MOCK_MARKET_TOKEN")
    if args.auto_advance_seconds is not None and args.auto_advance_seconds <= 0:
        parser.error("--auto-advance-seconds must be positive")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    config = MockConfig(
        data_path=args.data,
        token=token,
        roll_no=args.roll_no,
        session_id=args.session_id,
        warmup_rows=args.warmup_rows,
        event_seconds=args.event_seconds,
    )
    app = create_mock_app(config)
    stop = threading.Event()
    if args.auto_advance_seconds is not None:
        threading.Thread(
            target=_auto_advance,
            args=(app.state.market, args.auto_advance_seconds, stop),
            name="mock-auto-advance",
            daemon=True,
        ).start()
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    finally:
        stop.set()


if __name__ == "__main__":
    main()
