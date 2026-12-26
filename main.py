"""Run: python main.py   (reads .env if present)"""
import os
from pathlib import Path

import uvicorn

env = Path(__file__).with_name(".env")
if env.exists():
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))

from twiggy.app import create_app  # noqa: E402

if __name__ == "__main__":
    uvicorn.run(create_app(), host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8000")),
                # The order-tracking stream never ends by itself, so do not wait for it on Ctrl+C.
                timeout_graceful_shutdown=2)
