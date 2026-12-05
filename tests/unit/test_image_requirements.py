"""Docker images install exactly what uv.lock pins (Gate 5)."""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _pins(text: str) -> dict[str, str]:
    return {
        m[0].lower(): m[1] for m in re.findall(r"^([A-Za-z0-9_.\-]+)==([^\s;]+)", text, flags=re.M)
    }


def test_app_requirements_match_uv_export() -> None:
    uv = shutil.which("uv")
    assert uv is not None, "uv is required (CI installs it)"
    exported = subprocess.run(
        [
            uv,
            "export",
            "--locked",
            "--no-emit-project",
            "--no-default-groups",
            "--format",
            "requirements-txt",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    committed = (ROOT / "docker" / "app" / "requirements.txt").read_text(encoding="utf-8")
    assert _pins(committed) == _pins(exported), (
        "regenerate docker/app/requirements.txt with uv export"
    )
    assert committed.count("--hash=sha256:") == exported.count("--hash=sha256:")


def test_app_image_has_no_tooling_dependencies() -> None:
    pins = _pins((ROOT / "docker" / "app" / "requirements.txt").read_text(encoding="utf-8"))
    for forbidden in ("dvc", "dvc-data", "diskcache", "pytest", "ruff", "pip-audit", "mlflow"):
        assert forbidden not in pins, forbidden
    assert "mlflow-skinny" in pins


def test_mlflow_server_matches_the_client_version() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    client = next(p["version"] for p in lock["package"] if p["name"] == "mlflow-skinny")
    server = _pins((ROOT / "docker" / "mlflow" / "requirements.txt").read_text(encoding="utf-8"))
    assert server["mlflow"] == client
