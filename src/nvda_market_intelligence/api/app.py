"""Student REST API (DECISIONS.md D-015). Run with:

    uvicorn --factory nvda_market_intelligence.api.app:create_app --host 0.0.0.0 --port 8000

The API never contacts the instructor service and never writes agent state.
It reports the agent's state from STATE_DIR and the serving model from
MODEL_DIR (SHA-256 verified before loading, reloaded when the pointer changes).
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from prometheus_client.registry import CollectorRegistry

from nvda_market_intelligence.api.metrics import AgentStateCollector
from nvda_market_intelligence.config import Settings
from nvda_market_intelligence.lifecycle.registry import (
    ModelIntegrityError,
    ModelRegistry,
    RegistryError,
)
from nvda_market_intelligence.persistence.state import FileStateStore

log = logging.getLogger("nvda.api")


class ModelHolder:
    """Caches the active model; reloads (with hash check) when active.json changes."""

    def __init__(self, registry: ModelRegistry) -> None:
        self.registry = registry
        self._lock = threading.Lock()
        self._pointer: dict[str, Any] | None = None
        self.version: str | None = None
        self.error: str | None = None

    def refresh(self) -> tuple[bool, str | None]:
        with self._lock:
            try:
                pointer = self.registry.active()
                if pointer is None:
                    self._pointer, self.version, self.error = None, None, "no active model"
                elif pointer != self._pointer or self.version is None:
                    loaded = self.registry.load(pointer["model_version"])
                    if loaded.manifest["model_sha256"] != pointer["model_sha256"]:
                        raise ModelIntegrityError("pointer hash does not match the manifest")
                    self._pointer, self.version, self.error = pointer, loaded.version, None
                    log.info("serving model %s", loaded.version)
                else:
                    self.registry.verify(self.version)  # cheap re-hash: catches tampering
            except (ModelIntegrityError, RegistryError, OSError, ValueError, KeyError) as exc:
                self._pointer, self.version, self.error = None, None, type(exc).__name__
                log.warning("model not ready: %s", type(exc).__name__)
            return self.version is not None, self.version


def create_app(
    settings: Settings | None = None,
    *,
    state_dir: Path | None = None,
    model_dir: Path | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    store = FileStateStore(state_dir or Path(os.environ.get("STATE_DIR", "/state")))
    models = ModelHolder(ModelRegistry(model_dir or Path(os.environ.get("MODEL_DIR", "/models"))))

    registry = CollectorRegistry(auto_describe=True)
    registry.register(AgentStateCollector(store, models.refresh))

    app = FastAPI(
        title="NVDA Market Intelligence (student API)",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "roll_no": settings.roll_no}

    @app.get("/ready")
    def ready() -> JSONResponse:
        model_ok, version = models.refresh()
        ok = model_ok and store.is_readable()
        return JSONResponse({"ready": ok, "model_version": version}, status_code=200 if ok else 503)

    @app.get("/prediction/latest")
    def latest_prediction() -> JSONResponse:
        envelope = store.latest_prediction()
        if envelope is None:
            return JSONResponse(
                {"error_code": "NOT_FOUND", "message": "no prediction attempted yet"},
                status_code=404,
            )
        return JSONResponse(envelope)

    @app.get("/agent/status")
    def agent_status() -> dict[str, Any]:
        return store.agent_status(settings.roll_no).model_dump(mode="json")

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    return app
