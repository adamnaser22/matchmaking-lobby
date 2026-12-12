"""Prometheus metrics exposed on /metrics."""

from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter(
    "mm_http_requests_total",
    "HTTP requests handled, by method, route template and status code.",
    ["method", "route", "status"],
)

HTTP_LATENCY = Histogram(
    "mm_http_request_duration_seconds",
    "HTTP request duration in seconds, by method and route template.",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

QUEUE_SIZE = Gauge(
    "mm_queue_size",
    "Players currently searching for a match, by region.",
    ["region"],
)

MATCHES = Counter(
    "mm_matches_total",
    "Matches created, by region.",
    ["region"],
)

QUEUE_WAIT = Histogram(
    "mm_queue_wait_seconds",
    "How long a player waited in the queue before being matched.",
    buckets=(0.5, 1, 2, 5, 10, 15, 20, 30, 45, 60),
)

SKILL_GAP = Histogram(
    "mm_match_skill_gap",
    "Skill rating difference between the two players of a match.",
    buckets=(10, 25, 50, 100, 200, 300, 400, 600),
)

TIMEOUTS = Counter(
    "mm_timeouts_total",
    "Tickets that timed out without finding an opponent, by region.",
    ["region"],
)

CANCELLATIONS = Counter(
    "mm_cancellations_total",
    "Tickets cancelled by the player.",
)
