"""Request-scoped dependencies for settings, runtime, and authorization."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request, WebSocket, status
from fastapi.security import OAuth2PasswordBearer

from security.jwt_utils import verify_token
from security.rbac_utils import is_admin, is_trader


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")


def get_app_settings(request: Request) -> Any:
    return request.app.state.settings


def get_runtime(request: Request) -> Any:
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(status_code=503, detail="application_runtime_not_started")
    return runtime


def get_database_manager(request: Request) -> Any:
    return get_runtime(request).db_manager


def get_trading_manager(request: Request) -> Any:
    return get_runtime(request).trading_manager


def auth_users(settings: Any) -> dict[str, dict[str, Any]]:
    """Return explicitly configured users; demo users never exist in production."""
    auth_mode = str(settings.AUTH_MODE).strip().lower()
    environment = str(settings.ENVIRONMENT).strip().lower()
    if auth_mode == "env":
        if not settings.AUTH_USERNAME or not settings.AUTH_PASSWORD:
            return {}
        return {
            settings.AUTH_USERNAME: {
                "username": settings.AUTH_USERNAME,
                "password": settings.AUTH_PASSWORD,
                "roles": ["admin", "trader"],
            }
        }
    if settings.DEMO_AUTH_ENABLED and environment not in {"production", "prod", "staging"}:
        users = {}
        if settings.DEMO_USER_PASSWORD:
            users["user"] = {
                "username": "user",
                "password": settings.DEMO_USER_PASSWORD,
                "roles": ["trader"],
            }
        if settings.DEMO_ADMIN_PASSWORD:
            users["admin"] = {
                "username": "admin",
                "password": settings.DEMO_ADMIN_PASSWORD,
                "roles": ["admin", "trader"],
            }
        return users
    return {}


def database_auth_enabled(settings: Any) -> bool:
    return str(getattr(settings, "AUTH_MODE", "")).strip().lower() == "database"


def get_auth_service(request: Request) -> Any:
    service = getattr(request.app.state, "auth_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="database_auth_not_configured")
    return service


def get_credential_service(request: Request) -> Any:
    service = getattr(request.app.state, "credential_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="credential_service_not_configured")
    return service


def get_live_gate(request: Request) -> Any:
    gate = getattr(request.app.state, "live_gate", None)
    if gate is None:
        raise HTTPException(status_code=503, detail="live_gate_not_configured")
    return gate


def get_live_arm_store(request: Request) -> Any:
    store = getattr(request.app.state, "live_arm_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="live_arm_store_not_configured")
    return store


def get_connection_manager(request: Request) -> Any:
    manager = getattr(request.app.state, "connection_manager", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="connection_manager_not_configured")
    return manager


async def get_current_principal(
    request: Request,
    token: str = Depends(oauth2_scheme),
) -> Any:
    """Return the database-backed `AuthenticatedUser` (AUTH_MODE=database)."""
    settings = request.app.state.settings
    if not database_auth_enabled(settings):
        raise HTTPException(status_code=503, detail="database_auth_not_enabled")
    service = get_auth_service(request)
    try:
        return service.validate_access_token(token)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


async def get_current_user(
    request: Request,
    token: str = Depends(oauth2_scheme),
) -> dict[str, Any]:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    settings = request.app.state.settings
    if database_auth_enabled(settings):
        principal = await get_current_principal(request, token)
        return {
            "user_id": principal.user_id,
            "username": principal.username,
            "roles": list(principal.roles),
            "session_id": principal.session_id,
            "mfa_verified": bool(principal.mfa_verified),
            "auth_mode": "database",
        }
    users = auth_users(settings)
    if not users:
        raise credentials_exception
    payload = verify_token(
        token,
        credentials_exception,
        secret_key=settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    username = payload.get("sub")
    if not isinstance(username, str) or not username:
        raise credentials_exception
    if payload.get("token_use") == "passkey_preauth":
        raise credentials_exception
    if getattr(settings, "PASSKEY_MFA_REQUIRED", False) and payload.get("mfa_verified") is not True:
        raise credentials_exception
    user = users.get(username)
    if user is None:
        raise credentials_exception
    return user


async def get_passkey_registration_user(
    request: Request,
    token: str = Depends(oauth2_scheme),
) -> dict[str, Any]:
    """Password-session/preauth access is confined to first-time enrollment routes."""
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    settings = request.app.state.settings
    payload = verify_token(
        token, unauthorized, secret_key=settings.SECRET_KEY, algorithm=settings.ALGORITHM
    )
    username = payload.get("sub")
    if not isinstance(username, str) or not username:
        raise unauthorized
    user = auth_users(settings).get(username)
    if user is None:
        raise unauthorized
    if getattr(settings, "PASSKEY_MFA_REQUIRED", False):
        if payload.get("mfa_verified") is not True and not (
            payload.get("token_use") == "passkey_preauth"
            and payload.get("scope") == "passkey:register"
        ):
            raise unauthorized
    elif payload.get("token_use") == "passkey_preauth":
        raise unauthorized
    return user


async def get_passkey_authentication_user(
    request: Request,
    token: str = Depends(oauth2_scheme),
) -> dict[str, Any]:
    """Require the password-authenticated preauth token for the MFA ceremony."""
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    settings = request.app.state.settings
    if not getattr(settings, "PASSKEY_MFA_REQUIRED", False):
        raise HTTPException(status_code=403, detail="passkey_mfa_disabled")
    payload = verify_token(
        token, unauthorized, secret_key=settings.SECRET_KEY, algorithm=settings.ALGORITHM
    )
    username = payload.get("sub")
    if (
        not isinstance(username, str)
        or not username
        or payload.get("token_use") != "passkey_preauth"
        or payload.get("scope") != "passkey:authenticate"
        or payload.get("mfa_verified") is not False
    ):
        raise unauthorized
    user = auth_users(settings).get(username)
    if user is None:
        raise unauthorized
    return user


async def get_current_active_user(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return current_user


async def get_admin_user(
    current_user: dict[str, Any] = Depends(get_current_active_user),
) -> dict[str, Any]:
    if not is_admin(current_user.get("roles", [])):
        raise HTTPException(status_code=403, detail="Not enough permissions")
    return current_user


async def get_trader_user(
    current_user: dict[str, Any] = Depends(get_current_active_user),
) -> dict[str, Any]:
    if not is_trader(current_user.get("roles", [])):
        raise HTTPException(status_code=403, detail="Not enough permissions")
    return current_user


def _bearer_token(websocket: WebSocket) -> str | None:
    """Extrai o token do header Authorization: Bearer do handshake."""
    header = websocket.headers.get("authorization")
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


async def authenticate_websocket(websocket: WebSocket, *, token: str | None = None) -> dict[str, Any]:
    """Autentica o handshake sem expor credenciais em query string.

    Navegadores usam primeira mensagem JSON efêmera antes do accept; APIs usam
    header Authorization. Token em
    `?token=` vaza em logs de proxy, histórico e telemetria, portanto é
    recusado por padrão; `WS_ALLOW_QUERY_TOKEN=true` é uma exceção explícita de
    compatibilidade, nunca o caminho preferido.
    """
    settings = websocket.app.state.settings
    unauthorized = HTTPException(status_code=401, detail="Token inválido")
    query_token = websocket.query_params.get("token")
    allow_query_token = bool(getattr(settings, "WS_ALLOW_QUERY_TOKEN", False))
    if query_token and not allow_query_token:
        raise HTTPException(
            status_code=401,
            detail="Token em query string não é aceito; use o header Authorization: Bearer",
        )
    token = token or _bearer_token(websocket) or (query_token if allow_query_token else None)
    if not token:
        raise HTTPException(status_code=401, detail="Token obrigatório")
    if database_auth_enabled(settings):
        service = getattr(websocket.app.state, "auth_service", None)
        if service is None:
            raise HTTPException(status_code=503, detail="database_auth_not_configured")
        try:
            principal = service.validate_access_token(token)
        except Exception:
            raise unauthorized from None
        if not is_trader(principal.roles):
            raise HTTPException(status_code=403, detail="Permissão insuficiente")
        return {"user_id": principal.user_id, "username": principal.username, "roles": list(principal.roles), "session_id": principal.session_id, "auth_mode": "database"}
    payload = verify_token(
        token,
        unauthorized,
        secret_key=settings.SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )
    username = payload.get("sub")
    if not isinstance(username, str) or not username:
        raise unauthorized
    if payload.get("token_use") == "passkey_preauth":
        raise unauthorized
    if getattr(settings, "PASSKEY_MFA_REQUIRED", False) and payload.get("mfa_verified") is not True:
        raise unauthorized
    user = auth_users(settings).get(username)
    if not user or not is_trader(user.get("roles", [])):
        raise HTTPException(status_code=403, detail="Permissão insuficiente")
    return user
