"""The GHCR publish workflow stays pinned, multi-arch and push-only outside PRs (Gate 10)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows" / "publish.yml"


def _wf() -> dict:
    return yaml.safe_load(WF.read_text(encoding="utf-8"))


def test_every_action_is_pinned_by_commit_sha() -> None:
    uses = re.findall(r"uses:\s*(\S+)", WF.read_text(encoding="utf-8"))
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref


def test_builds_both_platforms_and_pushes_only_outside_pull_requests() -> None:
    steps = _wf()["jobs"]["image"]["steps"]
    build = next(s for s in steps if "build-push-action" in s.get("uses", ""))
    assert build["with"]["platforms"] == "linux/amd64,linux/arm64"
    assert build["with"]["push"] == "${{ github.event_name != 'pull_request' }}"
    login = next(s for s in steps if "login-action" in s.get("uses", ""))
    assert login["if"] == "github.event_name != 'pull_request'"
    assert "GIT_SHA=${{ github.sha }}" in build["with"]["build-args"]


def test_write_permission_is_scoped_to_the_publish_job() -> None:
    wf = _wf()
    assert wf["permissions"] == {"contents": "read"}
    assert wf["jobs"]["image"]["permissions"] == {"contents": "read", "packages": "write"}


def test_compose_can_run_the_published_image() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    for name in ("api", "agent", "mock-market"):
        assert compose["services"][name]["image"] == "${APP_IMAGE:-nvda-app:dev}", name
