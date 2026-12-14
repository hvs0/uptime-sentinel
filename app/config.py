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
