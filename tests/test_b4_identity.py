"""B4 identity: registration, lockout, tokens, password reset and MFA."""
from __future__ import annotations

import pytest
import jwt
from sqlalchemy import select

import database
from b4_support import (
    PASSWORD,
    bootstrap_actor,
    create_user,
    login,
    make_auth,
    make_settings,
    sqlite_factory,
)
from security.identity import (
    AccountDisabled,
    AccountLocked,
    InvalidCredentials,
    InvalidUsername,
    MfaInvalid,
    MfaRequired,
    RegistrationClosed,
    SessionInvalid,
    UsernameTaken,
    WeakPassword,
)
from security.totp import totp


@pytest.fixture()
def env():
    settings = make_settings(AUTH_LOGIN_MAX_FAILURES=3, AUTH_LOGIN_LOCKOUT_MINUTES=5)
    factory = sqlite_factory()
    auth = make_auth(settings, factory)
    return settings, factory, auth


def test_registration_and_duplicates(env):
    _settings, factory, auth = env
    view = create_user(auth, "alice")
    assert view.username == "alice"
    assert view.role == "trader"
    assert view.status == "active"

    with pytest.raises(UsernameTaken):
        auth.register_user("alice", PASSWORD)
    with pytest.raises(InvalidUsername):
        auth.register_user("A!", PASSWORD)
    with pytest.raises(WeakPassword):
        auth.register_user("bob", "short")

    with factory() as session:
        row = session.execute(
            select(database.AppUserV1).where(database.AppUserV1.username == "alice")
        ).scalar_one()
        assert row.password_hash.startswith("$argon2id$")
        assert PASSWORD not in row.password_hash


def test_self_registration_can_be_closed():
    settings = make_settings(AUTH_REGISTRATION_ENABLED=False)
    auth = make_auth(settings, sqlite_factory())
    with pytest.raises(RegistrationClosed):
        auth.register_user("alice", PASSWORD)
    # Admin provisioning still works.
    view = create_user(auth, "alice")
    assert view.user_id


def test_generic_login_error_unknown_vs_wrong_password(env):
    _settings, _factory, auth = env
    create_user(auth, "alice")
    with pytest.raises(InvalidCredentials) as unknown:
        auth.authenticate("ghost", PASSWORD)
    with pytest.raises(InvalidCredentials) as wrong:
        auth.authenticate("alice", "Wrong-Passw0rd!")
    assert str(unknown.value) == str(wrong.value)


def test_lockout_is_persisted_across_instances(env):
    settings, factory, auth = env
    create_user(auth, "alice")
    for _ in range(3):
        with pytest.raises(InvalidCredentials):
            auth.authenticate("alice", "Wrong-Passw0rd!")
    with pytest.raises(AccountLocked):
        auth.authenticate("alice", PASSWORD)

    fresh = make_auth(settings, factory)
    with pytest.raises(AccountLocked):
        fresh.authenticate("alice", PASSWORD)

    with factory() as session:
        row = session.execute(
            select(database.AppUserV1).where(database.AppUserV1.username == "alice")
        ).scalar_one()
        assert row.failed_login_count == 0
        assert row.locked_until is not None
        attempts = session.execute(select(database.AuthLoginAttemptV1)).scalars().all()
        assert len(attempts) >= 3


def test_disabled_account_and_status_revokes_sessions(env):
    _settings, factory, auth = env
    user = create_user(auth, "alice")
    principal, tokens = login(auth, "alice")
    admin = bootstrap_actor()

    view = auth.update_user_status(user.user_id, "disabled", actor=admin, reason="test")
    assert view.status == "disabled"
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tokens.access_token)
    with pytest.raises(AccountDisabled):
        auth.authenticate("alice", PASSWORD)
    auth.update_user_status(user.user_id, "active", actor=admin)
    assert auth.authenticate("alice", PASSWORD).tokens is not None


def test_role_change_bumps_token_version(env):
    _settings, _factory, auth = env
    user = create_user(auth, "alice")
    principal, tokens = login(auth, "alice")
    auth.update_user_role(user.user_id, "viewer", actor=bootstrap_actor())
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tokens.access_token)
    assert auth.get_user(user.user_id).role == "viewer"


def test_access_token_claims_and_tampering(env):
    settings, factory, auth = env
    create_user(auth, "alice")
    principal, tokens = login(auth, "alice")
    payload = jwt.decode(
        tokens.access_token,
        settings.SECRET_KEY,
        algorithms=[settings.ALGORITHM],
        audience=settings.AUTH_TOKEN_AUDIENCE,
        issuer=settings.AUTH_TOKEN_ISSUER,
    )
    assert payload["sub"] == principal.user_id
    assert payload["sid"] == tokens.session_id
    assert payload["typ"] == "access"
    assert payload["ver"] == 1
    assert "password" not in tokens.access_token.lower()

    with pytest.raises(SessionInvalid):
        auth.validate_access_token(
            jwt.encode(
                {**payload, "aud": "other-api"},
                settings.SECRET_KEY,
                algorithm=settings.ALGORITHM,
            )
        )
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(
            jwt.encode({**payload, "iss": "evil"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
        )
    import base64, json

    def _b64(value: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    unsigned = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(payload)}."
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(unsigned)
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tokens.access_token[:-4] + "AAAA")


def test_session_revocation_and_logout(env):
    _settings, _factory, auth = env
    create_user(auth, "alice")
    principal, tokens = login(auth, "alice")
    second, tokens2 = login(auth, "alice")
    sessions = auth.list_sessions(principal)
    assert len(sessions) >= 2
    auth.logout(principal)
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tokens.access_token)
    # The other session remains valid.
    assert auth.validate_access_token(tokens2.access_token).user_id == principal.user_id
    auth.revoke_all_sessions(principal.user_id, actor="test", reason="test")
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tokens2.access_token)


def test_password_reset_flow(env):
    _settings, _factory, auth = env
    create_user(auth, "alice")
    _principal, tokens = login(auth, "alice")
    requested = auth.request_password_reset("alice")
    assert requested.accepted is True
    assert requested.token
    # Unknown user gets the same generic answer without token.
    assert auth.request_password_reset("ghost").token is None

    new_password = "N3w-Str0ng-Passw0rd!"
    auth.confirm_password_reset(requested.token, new_password)
    with pytest.raises(InvalidCredentials):
        auth.authenticate("alice", PASSWORD)
    assert auth.authenticate("alice", new_password).tokens is not None
    # Token is single use.
    with pytest.raises(Exception):
        auth.confirm_password_reset(requested.token, new_password)
    # All old sessions were revoked.
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tokens.access_token)


def test_change_password_requires_current_and_revokes(env):
    _settings, _factory, auth = env
    create_user(auth, "alice")
    principal, tokens = login(auth, "alice")
    with pytest.raises(InvalidCredentials):
        auth.change_password(principal, "Wrong-Passw0rd!", "An0ther-Str0ng-Passw0rd!")
    auth.change_password(principal, PASSWORD, "An0ther-Str0ng-Passw0rd!")
    with pytest.raises(SessionInvalid):
        auth.validate_access_token(tokens.access_token)
    assert auth.authenticate("alice", "An0ther-Str0ng-Passw0rd!").tokens is not None


def test_mfa_enrollment_and_login(env):
    settings, _factory, auth = env
    settings.AUTH_MFA_ENABLED = True
    create_user(auth, "alice")
    principal, _tokens = login(auth, "alice")

    enrollment = auth.enroll_mfa(principal)
    secret = enrollment["secret"]
    assert enrollment["otpauth_uri"].startswith("otpauth://totp/")
    auth.confirm_mfa(principal, totp(secret))

    result = auth.authenticate("alice", PASSWORD)
    assert result.mfa_required is True
    assert result.mfa_token
    with pytest.raises(MfaInvalid):
        auth.verify_mfa_login(result.mfa_token, "000000")
    tokens = auth.verify_mfa_login(result.mfa_token, totp(secret))
    validated = auth.validate_access_token(tokens.access_token)
    assert validated.mfa_verified is True

    with pytest.raises(InvalidCredentials):
        auth.disable_mfa(validated, "Wrong-Passw0rd!")
    auth.disable_mfa(validated, PASSWORD)
    assert auth.authenticate("alice", PASSWORD).tokens is not None


def test_audit_events_never_store_secrets(env):
    _settings, factory, auth = env
    create_user(auth, "alice")
    login(auth, "alice")
    auth.request_password_reset("alice")
    with factory() as session:
        events = session.execute(select(database.AuthAuditEventV1)).scalars().all()
        assert events
        blob = " ".join(str(event.detail_json) + (event.username or "") for event in events)
        assert PASSWORD not in blob
        assert "password" not in blob.lower()
