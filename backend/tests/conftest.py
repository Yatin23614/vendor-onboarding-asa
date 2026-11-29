import os

import pytest

os.environ["VO_LLM"] = "off"
os.environ["VO_COOKIE_SECURE"] = "0"  # TestClient speaks http; production keeps Secure
os.environ["VO_STAGE_DELAY"] = "0"
os.environ["VO_TODAY"] = "2026-11-29"

from app import db, llm  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    db.reset_for_tests(tmp_path)
    llm._breakers.clear()  # one test's LLM failures must not pause the LLM for the next
    yield


@pytest.fixture
def api():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


@pytest.fixture
def reviewer():
    from app import auth

    user = auth.create_user("rae@example.test", "Rae Reviewer", "reviewer", "a long enough pw")
    user["password"] = "a long enough pw"
    return user


@pytest.fixture
def frozen_clock(monkeypatch):
    import datetime

    from app import auth

    class Clock:
        now = datetime.datetime(2026, 11, 29, 9, 0, tzinfo=datetime.timezone.utc)

        def advance(self, **kwargs):
            self.now += datetime.timedelta(**kwargs)

    clock = Clock()
    monkeypatch.setattr(auth, "_now", lambda: clock.now)
    return clock
