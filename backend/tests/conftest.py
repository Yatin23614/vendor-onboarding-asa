import os

import pytest

os.environ["VO_LLM"] = "off"
os.environ["VO_COOKIE_SECURE"] = "0"  # TestClient speaks http; production keeps Secure
os.environ["VO_STAGE_DELAY"] = "0"
os.environ["VO_TODAY"] = "2026-11-29"

from app import db, llm  # noqa: E402


@pytest.fixture(autouse=True)
def demo_mode_on(monkeypatch):
    """Sample routes exist only in demo mode (a live site has none). Tests of the live site turn it off."""
    monkeypatch.setenv("VO_DEMO_USERS", "1")


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    db.reset_for_tests(tmp_path)
    llm._breakers.clear()  # one test's LLM failures must not pause the LLM for the next
    from app import portal

    portal.reset_check_limits()  # the live document check's per-user counts are per process
    portal.reset_ifsc_limits()
    yield


def pytest_configure(config):
    config.addinivalue_line("markers", "real_auth: run with the real sign-in, not the seeded-admin override")
    config.addinivalue_line("markers", "live: calls the real outside services; needs VO_LIVE_TESTS=1")


@pytest.fixture(autouse=True)
def signed_in_admin(request, fresh_db):
    """Most tests are about the pipeline, not about who is asking: they run as a seeded admin.
    Tests of sign-in itself (`api`, `as_role`, or the `real_auth` marker) get the real thing."""
    if {"api", "as_role"} & set(request.fixturenames) or request.node.get_closest_marker("real_auth"):
        yield
        return
    from app import auth
    from app.main import app

    # Not stored in the users table, so tests of an empty table (seeding) still see it empty.
    admin = {"id": 0, "email": "test-admin@example.test", "name": "Test admin", "role": "admin", "active": 1}
    app.dependency_overrides[auth.current_user] = lambda: admin
    yield
    app.dependency_overrides.pop(auth.current_user, None)


@pytest.fixture
def as_role(api, monkeypatch):
    """A client for each role, signed in for real through the login route with the CSRF header set.
    They are the demo accounts, which sign in only in demo mode."""
    from app import auth

    monkeypatch.setenv("VO_DEMO_USERS", "1")

    def sign_in(role: str):
        from fastapi.testclient import TestClient

        email = f"{role}@example.test"
        if auth.find_user(email) is None:
            auth.create_user(email, f"Demo {role}", role, f"demo-password-{role}", actor="test",
                             company_name=auth.DEMO_VENDOR_COMPANY if role == "vendor" else None)
        client = TestClient(api.app)
        response = client.post("/api/auth/login", json={"email": email, "password": f"demo-password-{role}"})
        assert response.status_code == 200, response.text
        client.headers["X-CSRF-Token"] = response.json()["csrf"]
        return client

    return sign_in


@pytest.fixture
def api():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


@pytest.fixture
def reviewer():
    from app import auth

    user = auth.create_user("rae@example.test", "Rae Reviewer", "reviewer", "a long enough pw", actor="test")
    user["password"] = "a long enough pw"
    return user


@pytest.fixture
def frozen_clock(monkeypatch):
    import datetime

    from app import auth

    class Clock:
        # Later than the real clock, so accounts made before the clock froze are older than any attempt
        # (failed sign-ins from before a password was set don't count).
        now = datetime.datetime(2030, 1, 7, 9, 0, tzinfo=datetime.timezone.utc)

        def advance(self, **kwargs):
            self.now += datetime.timedelta(**kwargs)

    clock = Clock()
    monkeypatch.setattr(auth, "_now", lambda: clock.now)
    return clock
