"""Settings, read from the environment at call time so tests can override them."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
IST = timezone(timedelta(hours=5, minutes=30))

HIGH_VALUE_THRESHOLD = 2000      # rupees; above this the user is asked twice
CONFIRMATION_TTL_SECONDS = 300
TOKEN_TTL_SECONDS = 7 * 24 * 3600
TRAVEL_SPEED_KMPH = 20.0
MAX_QTY_PER_DISH = 50

CITY_CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}


def db_path() -> str:
    return os.getenv("DATABASE_PATH", str(ROOT / "twiggy.db"))


def sim_step_seconds() -> float:
    """How long an order stays in each status."""
    return float(os.getenv("SIM_STEP_SECONDS", "20"))


def enforce_hours() -> bool:
    return os.getenv("ENFORCE_HOURS", "true").lower() != "false"


def now_ist() -> datetime:
    return datetime.now(IST)
