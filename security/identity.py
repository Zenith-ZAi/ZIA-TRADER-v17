"""Identity and authentication service (B4).

Invariants:

- Passwords are Argon2id hashes; plaintext never touches the database or logs.
- Every access token is bound to a server-side session (`sid`) and to the
  user's `token_version`; revoked, expired or disabled identities are rejected.
- Refresh tokens are opaque, stored as SHA-256 hashes, rotated on every use and
  reuse revokes the whole session (theft detection).
- Login responses are generic for unknown user/wrong password; lockout is
  durable in `auth_login_attempt_v1` and `app_user_v1`.
- Audit events never contain passwords, tokens, codes or secret values.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from jwt.exceptions import InvalidTokenError as JWTError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import (
    AppUserV1,
    AuthAuditEventV1,
    AuthLoginAttemptV1,
    AuthRefreshTokenV1,
    AuthSessionV1,
    PasswordResetV1,
    UserMfaV1,
)
from security.jwt_utils import create_access_token, decode_token
from security.passwords import (
    Argon2idHasher,
    PasswordError,
    build_password_hasher,
    validate_password_policy,
)
from security.session_tokens import (
    SessionTokens,
    constant_time_token_equals,
    hash_token,
    new_csrf_token,
    new_refresh_token,
    pseudonymize,
)
from security.totp import generate_secret, provisioning_uri, verify_totp

_ROLES = frozenset({"admin", "trader", "viewer"})
_ROLE_EXPANSION = {
    "admin": ["admin", "trader"],
    "trader": ["trader"],
    "viewer": ["viewer"],
}
_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,63}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PRODUCTION = {"production", "prod", "staging"}
_ACCESS_LAST_USED_THROTTLE = timedelta(seconds=60)


class AuthError(RuntimeError):
    code = "auth_error"
    status_code = 400

    def __init__(self, message: str | None = None, *, detail: dict[str, Any] | None = None) -> None:
        super().__init__(message or self.code)
        self.detail = detail or {}


class InvalidCredentials(AuthError):
    code = "invalid_credentials"
    status_code = 401


class AccountLocked(AuthError):
    code = "account_locked"
    status_code = 429


class AccountDisabled(AuthError):
    code = "account_disabled"
    status_code = 403


class RegistrationClosed(AuthError):
    code = "registration_closed"
    status_code = 403


class UsernameTaken(AuthError):
    code = "username_taken"
    status_code = 409


class InvalidUsername(AuthError):
    code = "invalid_username"
    status_code = 400


class WeakPassword(AuthError):
    code = "weak_password"
    status_code = 400


class SessionInvalid(AuthError):
    code = "session_invalid"
    status_code = 401


class CsrfInvalid(AuthError):
    code = "csrf_invalid"
    status_code = 403


class ResetTokenInvalid(AuthError):
    code = "reset_token_invalid"
    status_code = 400


class MfaRequired(AuthError):
    code = "mfa_required"
    status_code = 401


class MfaInvalid(AuthError):
    code = "mfa_invalid"
    status_code = 401


class MfaDisabled(AuthError):
    code = "mfa_disabled"
    status_code = 403


class MfaAlreadyEnabled(AuthError):
    code = "mfa_already_enabled"
    status_code = 409


class NotFound(AuthError):
    code = "not_found"
    status_code = 404


class Conflict(AuthError):
    code = "conflict"
    status_code = 409


@dataclass(frozen=True)
class AuthenticatedUser:
    user_id: str
    username: str
    roles: list[str]
    session_id: str | None = None
    mfa_verified: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "username": self.username,
            "roles": list(self.roles),
            "session_id": self.session_id,
            "mfa_verified": self.mfa_verified,
        }


@dataclass(frozen=True)
class UserView:
    user_id: str
    username: str
    email: str | None
    role: str
    status: str
    mfa_active: bool
    last_login_at: datetime | None
    created_at: datetime


@dataclass
class LoginResult:
    tokens: SessionTokens | None = None
    mfa_required: bool = False
    mfa_token: str | None = None


@dataclass(frozen=True)
class PasswordResetRequested:
    accepted: bool = True
    token: str | None = None


@dataclass(frozen=True)
class SessionView:
    session_id: str
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime
    mfa_verified: bool
    current: bool


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _normalize_username(username: str) -> str:
    value = str(username or "").strip().lower()
    if not _USERNAME_RE.fullmatch(value):
        raise InvalidUsername(
            "username deve ter 3-64 caracteres, começar por letra/número e usar "
            "apenas letras minúsculas, números, ponto, hífen ou sublinhado"
        )
    return value


def _normalize_email(email: str | None) -> str | None:
    if email is None:
        return None
    value = str(email).strip().lower()
    if not value:
        return None
    if len(value) > 255 or not _EMAIL_RE.fullmatch(value):
        raise InvalidUsername("e-mail inválido")
    return value


def _roles_for(role: str) -> list[str]:
    return list(_ROLE_EXPANSION.get(role, []))


class AuthService:
    """Application service; the API layer maps `AuthError` to HTTP responses."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        settings: Any,
        *,
        hasher: Argon2idHasher | None = None,
        secret_cipher: Any | None = None,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._hasher = hasher or build_password_hasher(settings)
        self._clock = clock
        self._secret_cipher = secret_cipher
        self._pepper = str(getattr(settings, "SECRET_KEY", "") or "")
        self._issuer = str(getattr(settings, "AUTH_TOKEN_ISSUER", "zia-trader"))
        self._audience = str(getattr(settings, "AUTH_TOKEN_AUDIENCE", "zia-api"))

    # ------------------------------------------------------------------ util
    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def _ip(self, ip: str | None) -> str | None:
        return pseudonymize(ip, self._pepper)

    def _ua(self, user_agent: str | None) -> str | None:
        return pseudonymize(user_agent, self._pepper)

    def _password_policy(self, password: str, username: str, email: str | None) -> str:
        try:
            return validate_password_policy(
                password,
                username=username,
                email=email,
                min_length=int(getattr(self._settings, "AUTH_PASSWORD_MIN_LENGTH", 12)),
            )
        except PasswordError as exc:
            raise WeakPassword(str(exc)) from None

    def _audit(
        self,
        event_type: str,
        *,
        success: bool,
        user_id: str | None = None,
        username: str | None = None,
        ip_hash: str | None = None,
        ua_hash: str | None = None,
        correlation_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        safe_detail = {
            str(key)[:64]: value
            for key, value in (detail or {}).items()
            if isinstance(value, (str, int, float, bool, type(None)))
        }
        with self._session_factory() as session:
            with session.begin():
                session.add(
                    AuthAuditEventV1(
                        event_type=event_type[:64],
                        user_id=user_id,
                        username=username,
                        success=bool(success),
                        ip_hash=ip_hash,
                        user_agent_hash=ua_hash,
                        correlation_id=(correlation_id or None),
                        detail_json=safe_detail,
                    )
                )

    def _record_attempt(
        self, username: str, *, success: bool, ip_hash: str | None, failure_code: str | None
    ) -> None:
        with self._session_factory() as session:
            with session.begin():
                session.add(
                    AuthLoginAttemptV1(
                        username=username[:64],
                        ip_hash=ip_hash,
                        success=bool(success),
                        failure_code=failure_code,
                        attempted_at=self._now(),
                    )
                )

    @staticmethod
    def _stage_attempt(
        session: Any,
        username: str,
        *,
        success: bool,
        ip_hash: str | None,
        failure_code: str | None,
        now: datetime,
    ) -> None:
        """Stage a login-attempt row inside the caller's transaction."""
        session.add(
            AuthLoginAttemptV1(
                username=username[:64],
                ip_hash=ip_hash,
                success=bool(success),
                failure_code=failure_code,
                attempted_at=now,
            )
        )

    def _mfa_cipher(self) -> Any:
        if self._secret_cipher is None:
            from security.user_secret_store import build_user_secret_cipher

            self._secret_cipher = build_user_secret_cipher(
                self._settings, self._session_factory
            )
        return self._secret_cipher

    # ----------------------------------------------------------- registration
    def register_user(
        self,
        username: str,
        password: str,
        *,
        email: str | None = None,
        role: str = "trader",
        actor: AuthenticatedUser | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> UserView:
        """Create a user. Self-registration always creates a `trader`."""
        if actor is None and not bool(
            getattr(self._settings, "AUTH_REGISTRATION_ENABLED", False)
        ):
            raise RegistrationClosed("auto-registro desabilitado; peça provisão a um admin")
        if actor is not None and "admin" not in actor.roles:
            raise RegistrationClosed("somente admin pode provisionar usuários")
        normalized_role = str(role or "trader").strip().lower()
        if normalized_role not in _ROLES:
            raise InvalidUsername("role inválida")
        if actor is None:
            normalized_role = "trader"
        name = _normalize_username(username)
        mail = _normalize_email(email)
        clean_password = self._password_policy(password, name, mail)
        password_hash = self._hasher.hash(clean_password)
        user_id = str(uuid.uuid4())
        now = self._now()
        try:
            with self._session_factory() as session:
                with session.begin():
                    session.add(
                        AppUserV1(
                            id=user_id,
                            username=name,
                            email=mail,
                            password_hash=password_hash,
                            role=normalized_role,
                            status="active",
                            token_version=1,
                            failed_login_count=0,
                            password_changed_at=now,
                        )
                    )
        except IntegrityError:
            raise UsernameTaken("username ou e-mail já cadastrado") from None
        self._audit(
            "user_registered",
            success=True,
            user_id=user_id,
            username=name,
            ip_hash=self._ip(ip),
            ua_hash=self._ua(user_agent),
            detail={"role": normalized_role, "actor": actor.username if actor else "self"},
        )
        return self.get_user(user_id)

    def get_user(self, user_id: str) -> UserView:
        with self._session_factory() as session:
            row = session.execute(
                select(AppUserV1, UserMfaV1)
                .outerjoin(UserMfaV1, UserMfaV1.user_id == AppUserV1.id)
                .where(AppUserV1.id == str(user_id))
            ).one_or_none()
            if row is None:
                raise NotFound("usuário não encontrado")
            user, mfa = row
            return self._view(user, mfa)

    def get_user_by_username(self, username: str) -> UserView:
        with self._session_factory() as session:
            row = session.execute(
                select(AppUserV1, UserMfaV1)
                .outerjoin(UserMfaV1, UserMfaV1.user_id == AppUserV1.id)
                .where(AppUserV1.username == _normalize_username(username))
            ).one_or_none()
            if row is None:
                raise NotFound("usuário não encontrado")
            return self._view(row[0], row[1])

    @staticmethod
    def _view(user: AppUserV1, mfa: UserMfaV1 | None) -> UserView:
        return UserView(
            user_id=user.id,
            username=user.username,
            email=user.email,
            role=user.role,
            status=user.status,
            mfa_active=bool(mfa is not None and mfa.status == "active"),
            last_login_at=user.last_login_at,
            created_at=user.created_at,
        )

    def list_users(self, *, limit: int = 100) -> list[UserView]:
        with self._session_factory() as session:
            rows = session.execute(
                select(AppUserV1, UserMfaV1)
                .outerjoin(UserMfaV1, UserMfaV1.user_id == AppUserV1.id)
                .order_by(AppUserV1.created_at.desc())
                .limit(max(1, min(int(limit), 500)))
            ).all()
            return [self._view(user, mfa) for user, mfa in rows]

    def update_user_status(
        self,
        user_id: str,
        status: str,
        *,
        actor: AuthenticatedUser,
        reason: str | None = None,
    ) -> UserView:
        normalized = str(status).strip().lower()
        if normalized not in {"active", "disabled"}:
            raise InvalidUsername("status deve ser active ou disabled")
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                user = session.execute(
                    select(AppUserV1).where(AppUserV1.id == str(user_id)).with_for_update()
                ).scalar_one_or_none()
                if user is None:
                    raise NotFound("usuário não encontrado")
                user.status = normalized
                user.updated_at = now
                if normalized == "disabled":
                    user.token_version = int(user.token_version) + 1
                    self._revoke_sessions_locked(session, user.id, "user_disabled", now)
        self._audit(
            "user_status_changed",
            success=True,
            user_id=str(user_id),
            username=None,
            detail={"status": normalized, "actor": actor.username, "reason": (reason or "")[:120]},
        )
        return self.get_user(str(user_id))

    def update_user_role(
        self, user_id: str, role: str, *, actor: AuthenticatedUser
    ) -> UserView:
        normalized = str(role).strip().lower()
        if normalized not in _ROLES:
            raise InvalidUsername("role inválida")
        with self._session_factory() as session:
            with session.begin():
                user = session.execute(
                    select(AppUserV1).where(AppUserV1.id == str(user_id)).with_for_update()
                ).scalar_one_or_none()
                if user is None:
                    raise NotFound("usuário não encontrado")
                user.role = normalized
                user.token_version = int(user.token_version) + 1
                self._revoke_sessions_locked(
                    session, user.id, "role_changed", self._now()
                )
        self._audit(
            "user_role_changed",
            success=True,
            user_id=str(user_id),
            detail={"role": normalized, "actor": actor.username},
        )
        return self.get_user(str(user_id))

    # -------------------------------------------------------------- login
    def authenticate(
        self,
        username: str,
        password: str,
        *,
        ip: str | None = None,
        user_agent: str | None = None,
        correlation_id: str | None = None,
    ) -> LoginResult:
        try:
            name = _normalize_username(username)
        except InvalidUsername:
            # Unknown/ill-formed usernames get the same generic answer and cost.
            self._hasher.dummy_verify(password)
            self._audit(
                "login_failed",
                success=False,
                username=None,
                ip_hash=self._ip(ip),
                ua_hash=self._ua(user_agent),
                correlation_id=correlation_id,
                detail={"reason": "invalid_credentials"},
            )
            raise InvalidCredentials("credenciais inválidas") from None
        ip_hash = self._ip(ip)
        ua_hash = self._ua(user_agent)
        now = self._now()
        failure: Exception | None = None
        failure_code: str | None = None
        tokens: SessionTokens | None = None
        mfa_required = False
        user_id: str | None = None
        with self._session_factory() as session:
            with session.begin():
                user = session.execute(
                    select(AppUserV1).where(AppUserV1.username == name).with_for_update()
                ).scalar_one_or_none()
                if user is None:
                    self._hasher.dummy_verify(password)
                    self._stage_attempt(
                        session,
                        name,
                        success=False,
                        ip_hash=ip_hash,
                        failure_code="unknown_user",
                        now=now,
                    )
                    failure = InvalidCredentials("credenciais inválidas")
                    failure_code = "invalid_credentials"
                else:
                    user_id = user.id
                    password_ok = self._hasher.verify(user.password_hash, password)
                    if not password_ok:
                        user.failed_login_count = int(user.failed_login_count) + 1
                        max_failures = max(
                            1, int(getattr(self._settings, "AUTH_LOGIN_MAX_FAILURES", 5))
                        )
                        if int(user.failed_login_count) >= max_failures:
                            user.locked_until = now + timedelta(
                                minutes=int(
                                    getattr(self._settings, "AUTH_LOGIN_LOCKOUT_MINUTES", 15)
                                )
                            )
                            user.failed_login_count = 0
                        user.updated_at = now
                        self._stage_attempt(
                            session,
                            name,
                            success=False,
                            ip_hash=ip_hash,
                            failure_code="invalid_password",
                            now=now,
                        )
                        failure = InvalidCredentials("credenciais inválidas")
                        failure_code = "invalid_credentials"
                    elif user.locked_until is not None and user.locked_until > now:
                        self._stage_attempt(
                            session,
                            name,
                            success=False,
                            ip_hash=ip_hash,
                            failure_code="account_locked",
                            now=now,
                        )
                        failure = AccountLocked(
                            "conta temporariamente bloqueada por tentativas inválidas",
                            detail={
                                "retry_after": int((user.locked_until - now).total_seconds())
                            },
                        )
                        failure_code = "account_locked"
                    elif str(user.status) != "active":
                        self._stage_attempt(
                            session,
                            name,
                            success=False,
                            ip_hash=ip_hash,
                            failure_code="account_disabled",
                            now=now,
                        )
                        failure = AccountDisabled("conta desativada")
                        failure_code = "account_disabled"
                    else:
                        user.failed_login_count = 0
                        user.locked_until = None
                        user.last_login_at = now
                        user.updated_at = now
                        mfa = session.execute(
                            select(UserMfaV1).where(UserMfaV1.user_id == user.id)
                        ).scalar_one_or_none()
                        mfa_required = bool(mfa is not None and mfa.status == "active")
                        if not mfa_required:
                            tokens = self._issue_session_locked(session, user, mfa_verified=False)
                        self._stage_attempt(
                            session,
                            name,
                            success=True,
                            ip_hash=ip_hash,
                            failure_code="mfa_challenge" if mfa_required else None,
                            now=now,
                        )
        if failure is not None:
            self._audit(
                "login_failed",
                success=False,
                user_id=user_id,
                username=name if user_id is not None else None,
                ip_hash=ip_hash,
                ua_hash=ua_hash,
                correlation_id=correlation_id,
                detail={"reason": failure_code or "invalid_credentials"},
            )
            raise failure
        assert user_id is not None
        if tokens is not None:
            self._audit(
                "login_succeeded",
                success=True,
                user_id=user_id,
                username=name,
                ip_hash=ip_hash,
                ua_hash=ua_hash,
                correlation_id=correlation_id,
                detail={"mfa": False},
            )
            return LoginResult(tokens=tokens)
        mfa_token = create_access_token(
            {"sub": user_id, "typ": "mfa", "purpose": "mfa", "mfa_verified": False},
            expires_delta=timedelta(minutes=5),
            secret_key=self._settings.SECRET_KEY,
            algorithm=self._settings.ALGORITHM,
            issuer=self._issuer,
            audience=self._audience,
        )
        self._audit(
            "login_mfa_challenge",
            success=True,
            user_id=user_id,
            username=name,
            ip_hash=ip_hash,
            ua_hash=ua_hash,
            correlation_id=correlation_id,
        )
        return LoginResult(mfa_required=True, mfa_token=mfa_token)

    def _issue_session_locked(
        self, session: Session, user: AppUserV1, *, mfa_verified: bool
    ) -> SessionTokens:
        now = self._now()
        refresh_days = int(getattr(self._settings, "AUTH_REFRESH_TOKEN_DAYS", 14))
        absolute_days = int(getattr(self._settings, "AUTH_SESSION_ABSOLUTE_DAYS", 30))
        expires_at = now + timedelta(days=refresh_days)
        absolute_expires_at = now + timedelta(days=max(absolute_days, refresh_days))
        max_sessions = max(1, int(getattr(self._settings, "AUTH_MAX_SESSIONS_PER_USER", 10)))
        active = session.execute(
            select(AuthSessionV1)
            .where(AuthSessionV1.user_id == user.id, AuthSessionV1.status == "active")
            .order_by(AuthSessionV1.created_at.asc())
        ).scalars().all()
        excess = len(active) - max_sessions + 1
        for old in active[: max(0, excess)]:
            old.status = "revoked"
            old.revoked_at = now
            old.revoked_reason = "session_limit"
            session.execute(
                AuthRefreshTokenV1.__table__.update()
                .where(AuthRefreshTokenV1.session_id == old.id)
                .values(status="revoked")
            )
        session_id = str(uuid.uuid4())
        refresh_token = new_refresh_token()
        csrf_token = new_csrf_token()
        session.add(
            AuthSessionV1(
                id=session_id,
                user_id=user.id,
                status="active",
                mfa_verified=bool(mfa_verified),
                csrf_token_hash=hash_token(csrf_token),
                created_at=now,
                last_used_at=now,
                expires_at=expires_at,
                absolute_expires_at=absolute_expires_at,
            )
        )
        session.add(
            AuthRefreshTokenV1(
                id=str(uuid.uuid4()),
                session_id=session_id,
                token_hash=hash_token(refresh_token),
                status="active",
                issued_at=now,
                expires_at=expires_at,
            )
        )
        access_minutes = int(getattr(self._settings, "AUTH_ACCESS_TOKEN_MINUTES", 15))
        access_token = create_access_token(
            {
                "sub": user.id,
                "sid": session_id,
                "typ": "access",
                "roles": _roles_for(user.role),
                "ver": int(user.token_version),
                "mfa_verified": bool(mfa_verified),
                "jti": str(uuid.uuid4()),
            },
            expires_delta=timedelta(minutes=access_minutes),
            secret_key=self._settings.SECRET_KEY,
            algorithm=self._settings.ALGORITHM,
            issuer=self._issuer,
            audience=self._audience,
        )
        return SessionTokens(
            access_token=access_token,
            refresh_token=refresh_token,
            csrf_token=csrf_token,
            expires_in=access_minutes * 60,
            session_id=session_id,
            mfa_verified=bool(mfa_verified),
        )

    # ------------------------------------------------------ access validation
    def validate_access_token(self, token: str) -> AuthenticatedUser:
        try:
            payload = decode_token(
                token,
                secret_key=self._settings.SECRET_KEY,
                algorithm=self._settings.ALGORITHM,
                issuer=self._issuer,
                audience=self._audience,
            )
        except JWTError:
            raise SessionInvalid("token inválido ou expirado") from None
        if payload.get("typ") != "access":
            raise SessionInvalid("tipo de token inválido")
        user_id = payload.get("sub")
        session_id = payload.get("sid")
        version = payload.get("ver")
        if not isinstance(user_id, str) or not isinstance(session_id, str) or not isinstance(version, int):
            raise SessionInvalid("token sem sessão válida")
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = session.execute(
                    select(AuthSessionV1, AppUserV1)
                    .join(AppUserV1, AppUserV1.id == AuthSessionV1.user_id)
                    .where(AuthSessionV1.id == session_id)
                ).one_or_none()
                if row is None:
                    raise SessionInvalid("sessão inexistente")
                auth_session, user = row
                if auth_session.user_id != user_id:
                    raise SessionInvalid("sessão não pertence ao token")
                if str(auth_session.status) != "active":
                    raise SessionInvalid("sessão revogada")
                if auth_session.expires_at <= now or auth_session.absolute_expires_at <= now:
                    raise SessionInvalid("sessão expirada")
                if str(user.status) != "active":
                    raise SessionInvalid("usuário desativado")
                if int(user.token_version) != int(version):
                    raise SessionInvalid("token invalidado")
                if (
                    bool(getattr(self._settings, "AUTH_REQUIRE_MFA_FOR_ADMIN", False))
                    and user.role == "admin"
                    and not bool(auth_session.mfa_verified)
                ):
                    raise SessionInvalid("MFA obrigatório para admin")
                if now - auth_session.last_used_at > _ACCESS_LAST_USED_THROTTLE:
                    auth_session.last_used_at = now
                return AuthenticatedUser(
                    user_id=user.id,
                    username=user.username,
                    roles=_roles_for(user.role),
                    session_id=auth_session.id,
                    mfa_verified=bool(auth_session.mfa_verified),
                )

    # ---------------------------------------------------------------- refresh
    def refresh(
        self,
        refresh_token: str,
        *,
        csrf_cookie: str | None,
        csrf_header: str | None,
        ip: str | None = None,
        user_agent: str | None = None,
        correlation_id: str | None = None,
    ) -> SessionTokens:
        if not refresh_token:
            raise SessionInvalid("refresh ausente")
        if not csrf_cookie or not csrf_header or not constant_time_token_equals(
            csrf_cookie, csrf_header
        ):
            raise CsrfInvalid("token CSRF ausente ou divergente")
        now = self._now()
        token_hash = hash_token(refresh_token)
        reuse_detected = False
        revoked_user_id: str | None = None
        failure: Exception | None = None
        tokens: SessionTokens | None = None
        user: AppUserV1 | None = None
        audit_user_id: str | None = None
        audit_username: str | None = None
        with self._session_factory() as session:
            with session.begin():
                row = session.execute(
                    select(AuthRefreshTokenV1)
                    .where(AuthRefreshTokenV1.token_hash == token_hash)
                    .with_for_update()
                ).scalar_one_or_none()
                if row is None:
                    failure = SessionInvalid("refresh inválido")
                else:
                    auth_session = session.execute(
                        select(AuthSessionV1)
                        .where(AuthSessionV1.id == row.session_id)
                        .with_for_update()
                    ).scalar_one_or_none()
                    if auth_session is None:
                        failure = SessionInvalid("sessão inexistente")
                    elif str(row.status) == "used":
                        # Reuse of a rotated token: assume theft and kill every
                        # session of the user. The revocation must commit before
                        # the error is raised (flag + raise after the block).
                        reuse_detected = True
                        revoked_user_id = auth_session.user_id
                        self._revoke_sessions_locked(
                            session, auth_session.user_id, "refresh_reuse_detected", now
                        )
                    elif str(row.status) != "active" or row.expires_at <= now:
                        failure = SessionInvalid("refresh expirado ou revogado")
                    elif str(auth_session.status) != "active":
                        failure = SessionInvalid("sessão revogada")
                    elif (
                        auth_session.expires_at <= now
                        or auth_session.absolute_expires_at <= now
                    ):
                        failure = SessionInvalid("sessão expirada")
                    elif not constant_time_token_equals(
                        hash_token(csrf_header), str(auth_session.csrf_token_hash)
                    ):
                        failure = CsrfInvalid("token CSRF não corresponde à sessão")
                    else:
                        user = session.execute(
                            select(AppUserV1)
                            .where(AppUserV1.id == auth_session.user_id)
                            .with_for_update()
                        ).scalar_one_or_none()
                        if user is None or str(user.status) != "active":
                            failure = SessionInvalid("usuário indisponível")
                        else:
                            refresh_days = int(
                                getattr(self._settings, "AUTH_REFRESH_TOKEN_DAYS", 14)
                            )
                            new_refresh = new_refresh_token()
                            new_csrf = new_csrf_token()
                            row.status = "used"
                            row.used_at = now
                            row.replaced_by_hash = hash_token(new_refresh)
                            session.add(
                                AuthRefreshTokenV1(
                                    id=str(uuid.uuid4()),
                                    session_id=auth_session.id,
                                    token_hash=hash_token(new_refresh),
                                    status="active",
                                    issued_at=now,
                                    expires_at=now + timedelta(days=refresh_days),
                                )
                            )
                            auth_session.csrf_token_hash = hash_token(new_csrf)
                            auth_session.last_used_at = now
                            access_minutes = int(
                                getattr(self._settings, "AUTH_ACCESS_TOKEN_MINUTES", 15)
                            )
                            access_token = create_access_token(
                                {
                                    "sub": user.id,
                                    "sid": auth_session.id,
                                    "typ": "access",
                                    "roles": _roles_for(user.role),
                                    "ver": int(user.token_version),
                                    "mfa_verified": bool(auth_session.mfa_verified),
                                    "jti": str(uuid.uuid4()),
                                },
                                expires_delta=timedelta(minutes=access_minutes),
                                secret_key=self._settings.SECRET_KEY,
                                algorithm=self._settings.ALGORITHM,
                                issuer=self._issuer,
                                audience=self._audience,
                            )
                            tokens = SessionTokens(
                                access_token=access_token,
                                refresh_token=new_refresh,
                                csrf_token=new_csrf,
                                expires_in=access_minutes * 60,
                                session_id=auth_session.id,
                                mfa_verified=bool(auth_session.mfa_verified),
                            )
                            audit_user_id = user.id
                            audit_username = user.username
        if reuse_detected:
            self._audit(
                "refresh_reuse_detected",
                success=False,
                user_id=revoked_user_id,
                ip_hash=self._ip(ip),
                ua_hash=self._ua(user_agent),
                correlation_id=correlation_id,
            )
            raise SessionInvalid("refresh reutilizado; sessão revogada")
        if failure is not None:
            raise failure
        assert tokens is not None and audit_user_id is not None
        self._audit(
            "session_refreshed",
            success=True,
            user_id=audit_user_id,
            username=audit_username,
            ip_hash=self._ip(ip),
            ua_hash=self._ua(user_agent),
            correlation_id=correlation_id,
        )
        return tokens

    def _revoke_sessions_locked(
        self, session: Session, user_id: str, reason: str, now: datetime
    ) -> None:
        sessions = session.execute(
            select(AuthSessionV1).where(
                AuthSessionV1.user_id == user_id, AuthSessionV1.status == "active"
            )
        ).scalars().all()
        for item in sessions:
            item.status = "revoked"
            item.revoked_at = now
            item.revoked_reason = reason[:64]
        session.execute(
            AuthRefreshTokenV1.__table__.update()
            .where(AuthRefreshTokenV1.session_id.in_([item.id for item in sessions]))
            .values(status="revoked")
        )

    # ----------------------------------------------------------------- logout
    def logout(
        self,
        user: AuthenticatedUser,
        *,
        ip: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        if not user.session_id:
            raise SessionInvalid("sessão ausente")
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                auth_session = session.execute(
                    select(AuthSessionV1)
                    .where(
                        AuthSessionV1.id == user.session_id,
                        AuthSessionV1.user_id == user.user_id,
                    )
                    .with_for_update()
                ).scalar_one_or_none()
                if auth_session is None:
                    raise SessionInvalid("sessão inexistente")
                if str(auth_session.status) == "active":
                    auth_session.status = "revoked"
                    auth_session.revoked_at = now
                    auth_session.revoked_reason = "logout"
                session.execute(
                    AuthRefreshTokenV1.__table__.update()
                    .where(AuthRefreshTokenV1.session_id == auth_session.id)
                    .values(status="revoked")
                )
        self._audit(
            "logout",
            success=True,
            user_id=user.user_id,
            username=user.username,
            ip_hash=self._ip(ip),
            correlation_id=correlation_id,
        )

    def revoke_session(
        self,
        user: AuthenticatedUser,
        session_id: str,
        *,
        correlation_id: str | None = None,
    ) -> None:
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                auth_session = session.execute(
                    select(AuthSessionV1)
                    .where(
                        AuthSessionV1.id == str(session_id),
                        AuthSessionV1.user_id == user.user_id,
                    )
                    .with_for_update()
                ).scalar_one_or_none()
                if auth_session is None:
                    raise NotFound("sessão não encontrada")
                auth_session.status = "revoked"
                auth_session.revoked_at = now
                auth_session.revoked_reason = "user_revoked"
                session.execute(
                    AuthRefreshTokenV1.__table__.update()
                    .where(AuthRefreshTokenV1.session_id == auth_session.id)
                    .values(status="revoked")
                )
        self._audit(
            "session_revoked",
            success=True,
            user_id=user.user_id,
            username=user.username,
            correlation_id=correlation_id,
            detail={"session_id": str(session_id)},
        )

    def revoke_all_sessions(self, user_id: str, *, actor: str, reason: str) -> int:
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                count = int(
                    session.execute(
                        select(func.count())
                        .select_from(AuthSessionV1)
                        .where(
                            AuthSessionV1.user_id == str(user_id),
                            AuthSessionV1.status == "active",
                        )
                    ).scalar_one()
                )
                self._revoke_sessions_locked(session, str(user_id), reason, now)
        self._audit(
            "sessions_revoked",
            success=True,
            user_id=str(user_id),
            detail={"actor": actor, "reason": reason[:120], "count": count},
        )
        return count

    def list_sessions(self, user: AuthenticatedUser) -> list[SessionView]:
        with self._session_factory() as session:
            rows = session.execute(
                select(AuthSessionV1)
                .where(
                    AuthSessionV1.user_id == user.user_id,
                    AuthSessionV1.status == "active",
                    AuthSessionV1.expires_at > self._now(),
                )
                .order_by(AuthSessionV1.created_at.desc())
            ).scalars().all()
            return [
                SessionView(
                    session_id=row.id,
                    created_at=row.created_at,
                    last_used_at=row.last_used_at,
                    expires_at=row.expires_at,
                    mfa_verified=bool(row.mfa_verified),
                    current=(row.id == user.session_id),
                )
                for row in rows
            ]

    # --------------------------------------------------------- password reset
    def request_password_reset(
        self,
        username: str,
        *,
        ip: str | None = None,
        correlation_id: str | None = None,
    ) -> PasswordResetRequested:
        """Always returns the same answer; token is exposed only in dev opt-in."""
        token: str | None = None
        try:
            name = _normalize_username(username)
        except InvalidUsername:
            self._audit(
                "password_reset_requested",
                success=False,
                username=str(username or "")[:64],
                ip_hash=self._ip(ip),
                correlation_id=correlation_id,
                detail={"reason": "unknown"},
            )
            return PasswordResetRequested()
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                user = session.execute(
                    select(AppUserV1).where(AppUserV1.username == name)
                ).scalar_one_or_none()
                if user is not None and str(user.status) == "active":
                    session.execute(
                        PasswordResetV1.__table__.update()
                        .where(
                            PasswordResetV1.user_id == user.id,
                            PasswordResetV1.used_at.is_(None),
                        )
                        .values(used_at=now)
                    )
                    raw = new_refresh_token()
                    token = raw
                    session.add(
                        PasswordResetV1(
                            id=str(uuid.uuid4()),
                            user_id=user.id,
                            token_hash=hash_token(raw),
                            requested_ip_hash=self._ip(ip),
                            created_at=now,
                            expires_at=now
                            + timedelta(
                                minutes=int(
                                    getattr(
                                        self._settings,
                                        "AUTH_PASSWORD_RESET_TTL_MINUTES",
                                        30,
                                    )
                                )
                            ),
                        )
                    )
                    user_id = user.id
                else:
                    user_id = None
        environment = str(getattr(self._settings, "ENVIRONMENT", "development")).strip().lower()
        expose = bool(
            getattr(self._settings, "AUTH_PASSWORD_RESET_RETURN_TOKEN", False)
        ) and environment not in _PRODUCTION
        self._audit(
            "password_reset_requested",
            success=user_id is not None,
            user_id=user_id,
            username=name,
            ip_hash=self._ip(ip),
            correlation_id=correlation_id,
            detail={"delivery": "manual"},
        )
        return PasswordResetRequested(token=token if expose and token else None)

    def confirm_password_reset(
        self,
        token: str,
        new_password: str,
        *,
        ip: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = session.execute(
                    select(PasswordResetV1)
                    .where(PasswordResetV1.token_hash == hash_token(token))
                    .with_for_update()
                ).scalar_one_or_none()
                if row is None or row.used_at is not None or row.expires_at <= now:
                    raise ResetTokenInvalid("token de redefinição inválido ou expirado")
                user = session.execute(
                    select(AppUserV1)
                    .where(AppUserV1.id == row.user_id)
                    .with_for_update()
                ).scalar_one_or_none()
                if user is None or str(user.status) != "active":
                    raise ResetTokenInvalid("token de redefinição inválido ou expirado")
                clean = self._password_policy(new_password, user.username, user.email)
                user.password_hash = self._hasher.hash(clean)
                user.password_changed_at = now
                user.token_version = int(user.token_version) + 1
                user.failed_login_count = 0
                user.locked_until = None
                row.used_at = now
                self._revoke_sessions_locked(session, user.id, "password_reset", now)
                user_id = user.id
                username = user.username
        self._audit(
            "password_reset_completed",
            success=True,
            user_id=user_id,
            username=username,
            ip_hash=self._ip(ip),
            correlation_id=correlation_id,
        )

    def change_password(
        self,
        user: AuthenticatedUser,
        current_password: str,
        new_password: str,
        *,
        correlation_id: str | None = None,
    ) -> None:
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                row = session.execute(
                    select(AppUserV1)
                    .where(AppUserV1.id == user.user_id)
                    .with_for_update()
                ).scalar_one_or_none()
                if row is None or not self._hasher.verify(row.password_hash, current_password):
                    raise InvalidCredentials("senha atual inválida")
                clean = self._password_policy(new_password, row.username, row.email)
                row.password_hash = self._hasher.hash(clean)
                row.password_changed_at = now
                row.token_version = int(row.token_version) + 1
                self._revoke_sessions_locked(session, row.id, "password_changed", now)
        self._audit(
            "password_changed",
            success=True,
            user_id=user.user_id,
            username=user.username,
            correlation_id=correlation_id,
        )

    # -------------------------------------------------------------------- MFA
    def enroll_mfa(self, user: AuthenticatedUser) -> dict[str, str]:
        if not bool(getattr(self._settings, "AUTH_MFA_ENABLED", False)):
            raise MfaDisabled("MFA não está habilitado neste ambiente")
        secret = generate_secret()
        cipher = self._mfa_cipher()
        from security.user_secret_store import UserSecretContext

        context = UserSecretContext(user_id=user.user_id, secret_type="mfa_totp")
        with self._session_factory() as session:
            with session.begin():
                cipher.put(context, secret, session=session)
                row = session.execute(
                    select(UserMfaV1)
                    .where(UserMfaV1.user_id == user.user_id)
                    .with_for_update()
                ).scalar_one_or_none()
                if row is not None and row.status == "active":
                    raise MfaAlreadyEnabled("MFA já está ativo")
                if row is None:
                    session.add(
                        UserMfaV1(
                            user_id=user.user_id,
                            method="totp",
                            status="pending",
                            created_at=self._now(),
                        )
                    )
                else:
                    row.status = "pending"
        self._audit(
            "mfa_enrollment_started",
            success=True,
            user_id=user.user_id,
            username=user.username,
        )
        return {
            "secret": secret,
            "otpauth_uri": provisioning_uri(secret, username=user.username),
        }

    def confirm_mfa(self, user: AuthenticatedUser, code: str) -> None:
        secret = self._resolve_mfa_secret(user.user_id)
        if not verify_totp(secret, code):
            self._audit(
                "mfa_enrollment_failed",
                success=False,
                user_id=user.user_id,
                username=user.username,
            )
            raise MfaInvalid("código MFA inválido")
        with self._session_factory() as session:
            with session.begin():
                row = session.execute(
                    select(UserMfaV1)
                    .where(UserMfaV1.user_id == user.user_id)
                    .with_for_update()
                ).scalar_one_or_none()
                if row is None or row.status != "pending":
                    raise MfaInvalid("enrolamento MFA não iniciado")
                row.status = "active"
                row.confirmed_at = self._now()
        self._audit(
            "mfa_enabled",
            success=True,
            user_id=user.user_id,
            username=user.username,
        )

    def disable_mfa(self, user: AuthenticatedUser, password: str) -> None:
        with self._session_factory() as session:
            with session.begin():
                row = session.execute(
                    select(AppUserV1).where(AppUserV1.id == user.user_id)
                ).scalar_one_or_none()
                if row is None or not self._hasher.verify(row.password_hash, password):
                    raise InvalidCredentials("senha inválida")
                mfa = session.execute(
                    select(UserMfaV1).where(UserMfaV1.user_id == user.user_id)
                ).scalar_one_or_none()
                if mfa is not None:
                    mfa.status = "disabled"
                row.token_version = int(row.token_version) + 1
                self._revoke_sessions_locked(session, row.id, "mfa_disabled", self._now())
                cipher = self._mfa_cipher()
                from security.user_secret_store import UserSecretContext

                cipher.delete(
                    UserSecretContext(user_id=user.user_id, secret_type="mfa_totp"),
                    session=session,
                )
        self._audit(
            "mfa_disabled", success=True, user_id=user.user_id, username=user.username
        )

    def _resolve_mfa_secret(self, user_id: str) -> str:
        cipher = self._mfa_cipher()
        from security.user_secret_store import UserSecretContext

        return cipher.resolve(
            UserSecretContext(user_id=user_id, secret_type="mfa_totp")
        )

    def verify_mfa_login(
        self,
        mfa_token: str,
        code: str,
        *,
        ip: str | None = None,
        user_agent: str | None = None,
        correlation_id: str | None = None,
    ) -> SessionTokens:
        try:
            payload = decode_token(
                mfa_token,
                secret_key=self._settings.SECRET_KEY,
                algorithm=self._settings.ALGORITHM,
                issuer=self._issuer,
                audience=self._audience,
            )
        except JWTError:
            raise MfaInvalid("desafio MFA inválido ou expirado") from None
        if payload.get("typ") != "mfa" or payload.get("purpose") != "mfa":
            raise MfaInvalid("desafio MFA inválido")
        user_id = payload.get("sub")
        if not isinstance(user_id, str):
            raise MfaInvalid("desafio MFA inválido")
        now = self._now()
        with self._session_factory() as session:
            with session.begin():
                user = session.execute(
                    select(AppUserV1)
                    .where(AppUserV1.id == user_id)
                    .with_for_update()
                ).scalar_one_or_none()
                if user is None or str(user.status) != "active":
                    raise MfaInvalid("desafio MFA inválido")
                mfa = session.execute(
                    select(UserMfaV1).where(UserMfaV1.user_id == user.id)
                ).scalar_one_or_none()
                if mfa is None or mfa.status != "active":
                    raise MfaInvalid("MFA não está ativo")
                username = user.username
        secret = self._resolve_mfa_secret(user_id)
        if not verify_totp(secret, code):
            self._record_attempt(
                username,
                success=False,
                ip_hash=self._ip(ip),
                failure_code="mfa_invalid",
            )
            self._audit(
                "mfa_login_failed",
                success=False,
                user_id=user_id,
                username=username,
                ip_hash=self._ip(ip),
                ua_hash=self._ua(user_agent),
                correlation_id=correlation_id,
            )
            raise MfaInvalid("código MFA inválido")
        with self._session_factory() as session:
            with session.begin():
                user = session.execute(
                    select(AppUserV1)
                    .where(AppUserV1.id == user_id)
                    .with_for_update()
                ).scalar_one_or_none()
                if user is None or str(user.status) != "active":
                    raise MfaInvalid("desafio MFA inválido")
                mfa = session.execute(
                    select(UserMfaV1).where(UserMfaV1.user_id == user.id)
                ).scalar_one_or_none()
                mfa.last_used_at = now
                user.last_login_at = now
                tokens = self._issue_session_locked(session, user, mfa_verified=True)
                username = user.username
        self._audit(
            "login_succeeded",
            success=True,
            user_id=user_id,
            username=username,
            ip_hash=self._ip(ip),
            ua_hash=self._ua(user_agent),
            correlation_id=correlation_id,
            detail={"mfa": True},
        )
        return tokens

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def token_fingerprint(token: str) -> str:
        """Non-reversible fingerprint for correlation without storing the token."""
        return hashlib.sha256(str(token).encode("utf-8")).hexdigest()[:16]
