"""Prometheus exposition rendered from the shared state on every scrape (D-015).

Every required series exists before the first event, with value 0.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from prometheus_client.core import (
    CounterMetricFamily,
    GaugeMetricFamily,
    HistogramMetricFamily,
    Metric,
)
from prometheus_client.registry import Collector

from nvda_market_intelligence.persistence.state import LATENCY_BUCKETS, StateReader


class AgentStateCollector(Collector):
    def __init__(
        self, store: StateReader, model_info: Callable[[], tuple[bool, str | None]]
    ) -> None:
        self.store = store
        self.model_info = model_info

    def collect(self) -> Iterator[Metric]:
        m = self.store.metrics()

        predictions = CounterMetricFamily(
            "nvda_predictions", "Accepted prediction records by status", labels=["status"]
        )
        for status, value in sorted(m.predictions_total.items()):
            predictions.add_metric([status], value)
        yield predictions

        yield CounterMetricFamily(
            "nvda_data_validation_failures",
            "Market snapshots that failed validation",
            value=m.data_validation_failures_total,
        )
        yield GaugeMetricFamily(
            "nvda_drift_detected",
            "1 while an actionable drift episode is open",
            value=m.drift_detected,
        )

        retrains = CounterMetricFamily(
            "nvda_model_retrains", "Retraining attempts by outcome", labels=["outcome"]
        )
        for outcome, value in sorted(m.model_retrains_total.items()):
            retrains.add_metric([outcome], value)
        yield retrains

        yield CounterMetricFamily(
            "nvda_submission_failures",
            "Prediction submissions that failed",
            value=m.submission_failures_total,
        )

        buckets = [
            (str(b), c) for b, c in zip(LATENCY_BUCKETS, m.latency_bucket_counts, strict=True)
        ]
        buckets.append(("+Inf", m.latency_count))
        yield HistogramMetricFamily(
            "nvda_prediction_latency_seconds",
            "Event processing duration excluding polling",
            buckets=buckets,
            sum_value=m.latency_sum,
        )

        ready, version = self.model_info()
        yield GaugeMetricFamily("nvda_api_ready", "1 if /ready would return 200", value=int(ready))
        info = GaugeMetricFamily(
            "nvda_model_info", "Serving model version (value is always 1)", labels=["model_version"]
        )
        if version is not None:
            info.add_metric([version], 1)
        yield info
