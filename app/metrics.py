"""Prometheus metrics exported at /metrics."""
from prometheus_client import Counter, Gauge, Histogram

TARGET_UP = Gauge(
    "sentinel_target_up",
    "1 if the most recent check of the target succeeded, 0 otherwise.",
    ["target"],
)

CHECK_LATENCY = Histogram(
    "sentinel_check_latency_seconds",
    "Latency of each probe, in seconds.",
    ["target"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

CHECKS_TOTAL = Counter(
    "sentinel_checks_total",
    "Number of probes, labelled by outcome.",
    ["target", "result"],
)


def record(target: str, up: bool, latency_ms: float) -> None:
    """Update all metrics for one completed probe."""
    TARGET_UP.labels(target=target).set(1 if up else 0)
    CHECK_LATENCY.labels(target=target).observe(latency_ms / 1000.0)
    CHECKS_TOTAL.labels(target=target, result="up" if up else "down").inc()
