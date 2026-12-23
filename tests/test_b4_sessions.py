"""B4 sessions over HTTP: cookies, CSRF double-submit, rotation, reuse, MFA."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from b4_support import PASSWORD, create_user, make_auth, make_settings, make_test_app, sqlite_factory_file
from security.totp import totp


@pytest.fixture()
def client(tmp_path, monkeypatch):
    settings = make_settings(AUTH_MFA_ENABLED=True)
    factory = sqlite_factory_file(str(tmp_path / "sessions.db"))
    auth = make_auth(settings, factory)
    create_user(auth, "alice")
    app = make_test_app(settings, factory, monkeypatch)
    with TestClient(app) as test_client:
        # Use the injected MFA cipher instead of the (unavailable) KMS vault.
        app.state.auth_service = auth
        yield test_client, settings, factory, app


def _login(client: TestClient, username: str = "alice", password: str = PASSWORD):
    return client.post("/auth/login", json={"username": username, "password": password})


def test_login_sets_hardened_cookies(client):
    test_client, _settings, _factory, _app = client
    response = _login(test_client)
    assert response.status_code == 200
    body = response.json()
    assert body["access_token"]
    assert body["token_type"] == "bearer"
    assert "refresh_token" not in body
    assert "refresh" not in " ".join(body.keys())

    refresh_cookie = response.cookies.get("zia_refresh")
    csrf_cookie = response.cookies.get("zia_csrf")
    assert refresh_cookie and csrf_cookie
    assert not refresh_cookie.startswith("eyJ")
    set_cookie = response.headers.get_list("set-cookie")
    refresh_header = next(item for item in set_cookie if item.startswith("zia_refresh="))
    csrf_header = next(item for item in set_cookie if item.startswith("zia_csrf="))
    assert "HttpOnly" in refresh_header
    assert "HttpOnly" not in csrf_header
    assert "SameSite=lax" in refresh_header.lower() or "samesite=lax" in refresh_header.lower()
    assert "Path=/auth" in refresh_header

    me = test_client.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["username"] == "alice"


def test_wrong_password_returns_generic_error(client):
    test_client, *_ = client
    response = _login(test_client, password="Wrong-Passw0rd!")
    assert response.status_code == 401
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_credentials"
    unknown = _login(test_client, username="ghost")
    assert unknown.status_code == 401
    assert unknown.json()["detail"]["code"] == "invalid_credentials"


def test_refresh_requires_csrf_and_rotates(client):
    test_client, _settings, factory, _app = client
    login = _login(test_client)
    assert login.status_code == 200
    csrf = login.cookies.get("zia_csrf")
    old_refresh = login.cookies.get("zia_refresh")

    rotated = test_client.post("/auth/refresh", headers={"X-CSRF-Token": csrf})
    assert rotated.status_code == 200
    assert rotated.cookies.get("zia_refresh") != old_refresh
    assert rotated.json()["access_token"]

    # Replaying the old refresh token is theft: session is revoked.
    replay = test_client.post(
        "/auth/refresh",
        headers={"X-CSRF-Token": csrf},
        cookies={"zia_refresh": old_refresh, "zia_csrf": csrf},
    )
    assert replay.status_code == 401
    assert replay.headers.get("set-cookie")
    with factory() as session:
        from sqlalchemy import select

        import database

        sessions = session.execute(select(database.AuthSessionV1)).scalars().all()
        assert all(item.status == "revoked" for item in sessions)

    # A missing CSRF header is rejected before any token rotation.
    fresh = _login(test_client)
    assert fresh.status_code == 200
    no_header = test_client.post("/auth/refresh")
    assert no_header.status_code == 403
    assert no_header.json()["detail"]["code"] == "csrf_invalid"


def test_logout_revokes_and_clears_cookies(client):
    test_client, *_ = client
    login = _login(test_client)
    token = login.json()["access_token"]
    response = test_client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["status"] == "logged_out"
    cleared = " ".join(response.headers.get_list("set-cookie")).lower()
    assert "zia_refresh=" in cleared and "max-age=0" in cleared
    me = test_client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 401


def test_password_reset_over_api(client):
    test_client, *_ = client
    requested = test_client.post("/auth/password/reset-request", json={"username": "alice"})
    assert requested.status_code == 202
    token = requested.json()["reset_token"]
    confirmed = test_client.post(
        "/auth/password/reset-confirm",
        json={"token": token, "new_password": "N3w-Str0ng-Passw0rd!"},
    )
    assert confirmed.status_code == 200
    assert _login(test_client).status_code == 401
    assert _login(test_client, password="N3w-Str0ng-Passw0rd!").status_code == 200


def test_mfa_login_flow_over_api(client):
    test_client, _settings, _factory, _app = client
    login = _login(test_client)
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    enrollment = test_client.post("/auth/mfa/enroll", headers=headers)
    assert enrollment.status_code == 200
    secret = enrollment.json()["secret"]
    assert test_client.post("/auth/mfa/confirm", json={"code": totp(secret)}, headers=headers).status_code == 200

    challenge = _login(test_client)
    assert challenge.status_code == 200
    body = challenge.json()
    assert body["mfa_required"] is True
    assert "access_token" not in body
    bad = test_client.post(
        "/auth/mfa/verify", json={"mfa_token": body["mfa_token"], "code": "000000"}
    )
    assert bad.status_code == 401
    good = test_client.post(
        "/auth/mfa/verify", json={"mfa_token": body["mfa_token"], "code": totp(secret)}
    )
    assert good.status_code == 200
    assert good.json()["mfa_verified"] is True


def test_sessions_listing_and_revoke(client):
    test_client, *_ = client
    first = _login(test_client).json()
    second = _login(test_client).json()
    headers = {"Authorization": f"Bearer {second['access_token']}"}
    listing = test_client.get("/auth/sessions", headers=headers)
    assert listing.status_code == 200
    assert len(listing.json()) >= 2
    current = [item for item in listing.json() if item["current"]]
    assert len(current) == 1
    other = next(item for item in listing.json() if not item["current"])
    revoked = test_client.delete(f"/auth/sessions/{other['session_id']}", headers=headers)
    assert revoked.status_code == 200
    old = test_client.get(
        "/auth/me", headers={"Authorization": f"Bearer {first['access_token']}"}
    )
    assert old.status_code == 401


def test_admin_routes_require_admin(client):
    test_client, _settings, factory, _app = client
    from b4_support import bootstrap_actor

    auth = make_auth(_settings, factory)
    admin = auth.register_user("rootadmin", PASSWORD, role="admin", actor=bootstrap_actor())
    admin_tokens = auth.authenticate("rootadmin", PASSWORD).tokens
    user_tokens = _login(test_client).json()
    denied = test_client.get(
        "/auth/users", headers={"Authorization": f"Bearer {user_tokens['access_token']}"}
    )
    assert denied.status_code == 403
    allowed = test_client.get(
        "/auth/users", headers={"Authorization": f"Bearer {admin_tokens.access_token}"}
    )
    assert allowed.status_code == 200
    assert any(item["username"] == "rootadmin" for item in allowed.json())
