"""Monitoring configuration is consistent with the exported metrics and keeps secrets out (Gate 8).

`promtool check config`, `promtool test rules` and `amtool check-config` run in CI
through the pinned images; these tests need no Docker.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from prometheus_client.parser import text_string_to_metric_families

from nvda_market_intelligence.api.metrics import AgentStateCollector
from nvda_market_intelligence.persistence.state import FileStateStore

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
MON = ROOT / "monitoring"
_METRIC = re.compile(r"\b(nvda_[a-z_]+|up)\b")


def _exported(tmp_path: Path) -> set[str]:
    from prometheus_client import CollectorRegistry, generate_latest

    reg = CollectorRegistry()

    reg.register(AgentStateCollector(FileStateStore(tmp_path), lambda: (True, "nvda-v2")))
    names: set[str] = set()
    for fam in text_string_to_metric_families(generate_latest(reg).decode()):
        names.update(s.name for s in fam.samples)
    return names


def _rule_exprs() -> list[str]:
    rules = yaml.safe_load((MON / "prometheus/rules/nvda.yml").read_text(encoding="utf-8"))
    return [r["expr"] for g in rules["groups"] for r in g["rules"]]


def _dashboard_exprs() -> list[str]:
    dash = json.loads((MON / "grafana/dashboards/nvda-overview.json").read_text(encoding="utf-8"))
    return [t["expr"] for p in dash["panels"] for t in p["targets"]]


def test_required_alerts_exist() -> None:
    rules = yaml.safe_load((MON / "prometheus/rules/nvda.yml").read_text(encoding="utf-8"))
    names = {r["alert"] for g in rules["groups"] for r in g["rules"]}
    assert {
        "NvdaApiDown",
        "NvdaDataQualityFailure",
        "NvdaDriftDetected",
        "NvdaRetrainFailed",
    } <= names


def test_alert_and_dashboard_queries_use_exported_metrics(tmp_path: Path) -> None:
    exported = _exported(tmp_path) | {"up"}
    for expr in _rule_exprs() + _dashboard_exprs():
        for name in _METRIC.findall(expr):
            base = re.sub(r"_(bucket|sum|count)$", "", name)
            assert name in exported or base in exported or f"{base}_bucket" in exported, (
                f"{name} in {expr!r} is not exported"
            )


def test_alertmanager_reads_webhook_from_secret_file_only() -> None:
    text = (MON / "alertmanager/alertmanager.yml").read_text(encoding="utf-8")
    cfg = yaml.safe_load(text)
    (slack,) = cfg["receivers"][0]["slack_configs"]
    assert slack["api_url_file"] == "/run/secrets/slack_webhook_url"
    assert "api_url" not in slack
    assert "hooks.slack.com" not in text


def test_no_slack_webhook_anywhere_in_tracked_text() -> None:
    import subprocess

    files = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    pattern = re.compile(r"hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]+")
    for f in files:
        path = ROOT / f
        if path.suffix in {".csv", ".pkl", ".joblib"} or not path.is_file():
            continue
        assert not pattern.search(path.read_text(encoding="utf-8", errors="ignore")), f


def test_monitoring_ports_bind_to_localhost_and_images_are_pinned() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    for name in ("prometheus", "alertmanager", "grafana"):
        svc = compose["services"][name]
        assert "@sha256:" in svc["image"], name
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), (name, port)
    assert "slack_webhook_url" in compose["services"]["alertmanager"]["secrets"]
    grafana_env = compose["services"]["grafana"]["environment"]
    assert "GF_SECURITY_ADMIN_PASSWORD" not in grafana_env
    assert grafana_env["GF_SECURITY_ADMIN_PASSWORD__FILE"].startswith("/run/secrets/")
