"""Dependency policy (Gate 2, DECISIONS.md D-012).

DVC is a development and CI tool. It, and its transitive `diskcache`
(CVE-2025-69872, no fix available), must never reach the runtime dependency
closure that ships in the application image.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "nvda-market-intelligence"
FORBIDDEN_AT_RUNTIME = {"dvc", "dvc-data", "diskcache"}


def runtime_closure() -> set[str]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages = {p["name"]: p for p in lock["package"]}
    root = packages[PROJECT]
    queue = [d["name"] for d in root.get("dependencies", [])]  # main deps only, no groups
    seen: set[str] = set()
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        queue.extend(d["name"] for d in packages[name].get("dependencies", []))
    return seen


def test_runtime_closure_is_computed_from_the_lockfile() -> None:
    closure = runtime_closure()
    assert {"pandas", "numpy"} <= closure


def test_dvc_and_diskcache_never_enter_runtime_dependencies() -> None:
    assert not FORBIDDEN_AT_RUNTIME & runtime_closure()


def test_dvc_is_pinned_in_its_own_group() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert not any(d.startswith("dvc") for d in pyproject["project"]["dependencies"])
    assert any(d.startswith("dvc==") for d in pyproject["dependency-groups"]["dvc"])
