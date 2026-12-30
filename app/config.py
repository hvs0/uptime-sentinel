"""Settings read from environment variables."""
import os

# SQLAlchemy URL. SQLite locally; set a Postgres URL for a shared deployment.
DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./sentinel.db")

# How often the poller wakes up to look for due targets, in seconds.
POLL_SECONDS: float = float(os.getenv("SENTINEL_POLL_SECONDS", "15"))

# Per-request timeout for each check, in seconds.
CHECK_TIMEOUT_SECONDS: float = float(os.getenv("SENTINEL_CHECK_TIMEOUT_SECONDS", "5"))

# Set to 1 to run the API without the background poller (used by tests).
POLLER_DISABLED: bool = os.getenv("SENTINEL_DISABLE_POLLER", "0") == "1"

# Public demo is read-only unless its owner enables mutation with a strong token.
ADMIN_TOKEN: str = os.getenv("SENTINEL_ADMIN_TOKEN", "")
MAX_TARGETS = 50
MAX_CONCURRENT_PROBES = 8
# Expose target URLs/names/history publicly only after explicit operator opt-in.
PUBLIC_READ = os.getenv("SENTINEL_PUBLIC_READ", "0") == "1"
# Public metrics are separately opt-in; Docker Compose enables this on loopback.
PUBLIC_METRICS = os.getenv("SENTINEL_PUBLIC_METRICS", "0") == "1"
