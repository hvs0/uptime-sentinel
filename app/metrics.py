"""Prometheus metrics exported at /metrics."""
from prometheus_client import Counter, Gauge, Histogram

TARGET_UP = Gauge(
    "sentinel_target_up",
    "1 if the last persisted check succeeded, 0 otherwise (target label is numeric ID).",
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


LAST_CHECK = Gauge("sentinel_target_last_check_timestamp_seconds", "Timestamp of the last persisted observation.", ["target"])


def record(target: str, up: bool, latency_ms: float, checked_at: float | None = None) -> None:
    """Update all metrics for one completed probe."""
    TARGET_UP.labels(target=target).set(1 if up else 0)
    CHECK_LATENCY.labels(target=target).observe(latency_ms / 1000.0)
    CHECKS_TOTAL.labels(target=target, result="up" if up else "down").inc()
    if checked_at is not None:
        LAST_CHECK.labels(target=target).set(checked_at)


def restore(target: str, up: bool, checked_at: float) -> None:
    """Recover last actual observation, not a synthetic success or counter."""
    TARGET_UP.labels(target=target).set(1 if up else 0)
    LAST_CHECK.labels(target=target).set(checked_at)


def remove(target: str) -> None:
    """Delete only this target's in-process time series after DB commit."""
    TARGET_UP.remove(target)
    LAST_CHECK.remove(target)
    CHECK_LATENCY.remove(target)
    CHECKS_TOTAL.remove(target, "up")
    CHECKS_TOTAL.remove(target, "down")
