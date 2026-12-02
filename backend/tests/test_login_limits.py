"""Sign-in limits per address (security M1), on top of the per-email lock, and the admin unlock route."""

from fastapi.testclient import TestClient

from app import auth, db
from app.main import app


def _from(address: str) -> TestClient:
    return TestClient(app, client=(address, 50000))


def _try(client, email, password="wrong wrong wrong"):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_one_address_spraying_many_emails_is_slowed(api, reviewer, frozen_clock):
    sprayer = _from("198.51.100.7")
    for i in range(auth.IP_MAX_FAILURES):
        assert _try(sprayer, f"user{i}@example.test").status_code == 401
    refused = _try(sprayer, "another@example.test")
    assert refused.status_code == 429 and refused.json()["detail"] == auth.TOO_MANY_FROM_ADDRESS
    # Even the right password is refused from that address while it is blocked...
    assert _try(sprayer, reviewer["email"], reviewer["password"]).status_code == 429
    # ...but the account itself is not locked: the owner signs in from elsewhere.
    assert _try(_from("203.0.113.20"), reviewer["email"], reviewer["password"]).status_code == 200
    # Refused tries are not recorded, so the block ends 10 minutes after the failures.
    frozen_clock.advance(minutes=10, seconds=1)
    assert _try(sprayer, reviewer["email"], reviewer["password"]).status_code == 200


def test_the_per_email_lock_still_holds_from_any_address(api, reviewer, frozen_clock):
    attacker = _from("198.51.100.8")
    for _ in range(auth.MAX_FAILURES):
        assert _try(attacker, reviewer["email"]).status_code == 401
    # The right password from the real owner's address cannot get past a lock someone else caused.
    owner = _from("203.0.113.21")
    locked = _try(owner, reviewer["email"], reviewer["password"])
    assert locked.status_code == 429 and locked.json()["detail"] == "Too many failed attempts. Try again in 15 minutes."


def test_an_admin_unlocks_from_the_users_api_and_it_is_audited(as_role, reviewer, frozen_clock):
    admin = as_role("admin")
    attacker = _from("198.51.100.9")
    for _ in range(auth.MAX_FAILURES):
        _try(attacker, reviewer["email"])
    listed = {u["email"]: u for u in admin.get("/api/users").json()}
    assert listed[reviewer["email"]]["locked"] is True
    response = admin.post(f"/api/users/{reviewer['id']}/unlock")
    assert response.status_code == 200 and response.json() == {"ok": True}
    frozen_clock.advance(seconds=1)
    assert _try(_from("203.0.113.22"), reviewer["email"], reviewer["password"]).status_code == 200
    line = db.conn().execute("SELECT actor, detail FROM audit WHERE action = 'login_unlocked'").fetchone()
    assert line["actor"] == "admin@example.test" and reviewer["email"] in line["detail"]
    assert admin.post("/api/users/999999/unlock").status_code == 404


def test_unlock_is_for_admins_only(as_role, reviewer):
    for role in ("viewer", "reviewer"):
        assert as_role(role).post(f"/api/users/{reviewer['id']}/unlock").status_code == 403
