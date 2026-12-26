import asyncio
import socket
import threading
import time

import httpx2
import pytest
import uvicorn

from twiggy import app as app_module


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    """A real server on a random port, with a swappable scripted LLM."""
    import os
    os.environ.update(DATABASE_PATH=str(tmp_path_factory.mktemp("db") / "test.db"),
                      ENFORCE_HOURS="false", SIM_STEP_SECONDS="3600")
    holder = {}
    app = app_module.create_app(llm_factory=lambda: holder["llm"])
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    uv = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if uv.started:
            break
        time.sleep(0.05)
    holder.update(url=f"http://127.0.0.1:{port}", app=app)
    yield holder
    uv.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def new_user(server):
    def make(**profile):
        profile = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
        response = httpx2.post(server["url"] + "/api/eval/token", json=profile)
        response.raise_for_status()
        return response.json()["token"]
    return make


@pytest.fixture
def run():
    return asyncio.run
