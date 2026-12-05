"""Model store, integrity checks and the atomic active pointer (Gate 4, D-014)."""

from __future__ import annotations

import json

import joblib
import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression

from nvda_market_intelligence.lifecycle.registry import (
    ModelIntegrityError,
    ModelRegistry,
    RegistryError,
    sha256_bytes,
)
from nvda_market_intelligence.lifecycle.train import serialize

pytestmark = pytest.mark.unit


def _artifact(seed: int) -> bytes:
    rng = np.random.default_rng(seed)
    X, y = rng.normal(size=(40, 3)), np.tile([0, 1], 20)
    return serialize(LogisticRegression().fit(X, y))


def _manifest(version: str, artifact: bytes) -> dict:
    return {"model_version": version, "model_sha256": sha256_bytes(artifact)}


@pytest.fixture
def reg(tmp_path) -> ModelRegistry:
    return ModelRegistry(tmp_path / "models")


def _add(reg: ModelRegistry, seed: int) -> str:
    version = reg.next_version()
    art = _artifact(seed)
    reg.register(version, art, _manifest(version, art))
    return version


def test_versions_are_sequential(reg) -> None:
    assert reg.next_version() == "nvda-v1"
    assert [_add(reg, s) for s in range(3)] == ["nvda-v1", "nvda-v2", "nvda-v3"]
    assert reg.list_versions() == ["nvda-v1", "nvda-v2", "nvda-v3"]


def test_versions_sort_numerically(reg) -> None:
    for _ in range(11):
        _add(reg, 0)
    assert reg.list_versions()[-2:] == ["nvda-v10", "nvda-v11"]
    assert reg.next_version() == "nvda-v12"


def test_versions_are_immutable(reg) -> None:
    v = _add(reg, 0)
    before = (reg.version_dir(v) / "model.joblib").read_bytes()
    art = _artifact(1)
    with pytest.raises(RegistryError, match="immutable"):
        reg.register(v, art, _manifest(v, art))
    assert (reg.version_dir(v) / "model.joblib").read_bytes() == before


def test_register_rejects_a_wrong_hash_or_version(reg) -> None:
    art = _artifact(0)
    with pytest.raises(ModelIntegrityError):
        reg.register("nvda-v1", art, {"model_version": "nvda-v1", "model_sha256": "0" * 64})
    with pytest.raises(RegistryError):
        reg.register("nvda-v1", art, _manifest("nvda-v2", art))
    with pytest.raises(RegistryError):
        reg.register("../evil", art, _manifest("../evil", art))
    assert reg.list_versions() == []


def test_load_returns_a_working_model(reg) -> None:
    v = _add(reg, 0)
    loaded = reg.load(v)
    assert loaded.version == v
    assert loaded.model.predict_proba(np.zeros((2, 3))).shape == (2, 2)


def test_tampered_artifact_is_refused_before_unpickling(reg, monkeypatch) -> None:
    v = _add(reg, 0)
    path = reg.version_dir(v) / "model.joblib"
    path.write_bytes(path.read_bytes() + b"\x00")
    calls = []
    monkeypatch.setattr(joblib, "load", lambda *a, **k: calls.append(a))
    with pytest.raises(ModelIntegrityError):
        reg.load(v)
    assert calls == []  # never deserialized


def test_activation_writes_pointer_and_history(reg) -> None:
    v1, v2 = _add(reg, 0), _add(reg, 1)
    assert reg.active_version() is None
    p1 = reg.activate(v1, reason="initial")
    p2 = reg.activate(v2, reason="subsequent")
    assert p1["previous_model_version"] is None
    assert p2["previous_model_version"] == v1
    assert reg.active_version() == v2
    assert reg.active()["model_sha256"] == reg.manifest(v2)["model_sha256"]
    history = [json.loads(line) for line in reg.history_path.read_text().splitlines()]
    assert [h["model_version"] for h in history] == [v1, v2]
    assert not list(reg.root.glob(".active.json.*"))  # no temp files left behind


def test_corrupt_candidate_cannot_be_activated(reg) -> None:
    v1, v2 = _add(reg, 0), _add(reg, 1)
    reg.activate(v1, reason="initial")
    (reg.version_dir(v2) / "model.joblib").write_bytes(b"not a model")
    with pytest.raises(ModelIntegrityError):
        reg.activate(v2, reason="should fail")
    assert reg.active_version() == v1  # incumbent keeps serving


def test_failed_pointer_write_keeps_the_old_pointer(reg, monkeypatch) -> None:
    v1, v2 = _add(reg, 0), _add(reg, 1)
    reg.activate(v1, reason="initial")
    before = reg.active_path.read_bytes()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr("os.fsync", boom)
    with pytest.raises(OSError, match="disk full"):
        reg.activate(v2, reason="interrupted")
    assert reg.active_path.read_bytes() == before
    assert not list(reg.root.glob(".active.json.*"))


def test_rollback_restores_previous(reg) -> None:
    v1, v2 = _add(reg, 0), _add(reg, 1)
    reg.activate(v1, reason="initial")
    reg.activate(v2, reason="subsequent")
    pointer = reg.rollback(reason="test")
    assert pointer["model_version"] == v1
    assert reg.load_active().version == v1
    last = json.loads(reg.history_path.read_text().splitlines()[-1])
    assert last["action"] == "ROLLBACK"


def test_rollback_and_load_need_state(reg) -> None:
    with pytest.raises(RegistryError):
        reg.load_active()
    v1 = _add(reg, 0)
    reg.activate(v1, reason="initial")
    with pytest.raises(RegistryError):
        reg.rollback(reason="nothing before v1")
    with pytest.raises(RegistryError):
        reg.manifest("nvda-v9")
