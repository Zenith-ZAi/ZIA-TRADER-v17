"""B4 identity routes: database-backed login, sessions, MFA and admin users.

Tokens: short-lived JWT access token returned in the body; opaque refresh token
and CSRF token delivered as HttpOnly/JS-readable cookies. The refresh cookie is
`HttpOnly` and `SameSite=Lax|Strict`; CSRF uses double-submit (cookie + header).
Nothing is stored in localStorage by this API.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from api.dependencies import (
    database_auth_enabled,
    get_app_settings,
    get_auth_service,
    get_current_principal,
)
from security.identity import (
    AuthError,
    AuthenticatedUser,
    InvalidCredentials,
    SessionInvalid,
)

router = APIRouter(prefix="/auth", tags=["identity"])

REFRESH_COOKIE = "zia_refresh"
CSRF_COOKIE = "zia_csrf"
CSRF_HEADER = "X-CSRF-Token"
COOKIE_PATH = "/auth"


# ------------------------------------------------------------------ schemas
class RegisterBody(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    email: str | None = Field(default=None, max_length=255)


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class MfaVerifyBody(BaseModel):
    mfa_token: str = Field(min_length=10, max_length=4096)
    code: str = Field(min_length=6, max_length=8)


class ResetRequestBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class ResetConfirmBody(BaseModel):
    token: str = Field(min_length=10, max_length=512)
    new_password: str = Field(min_length=8, max_length=256)


class ChangePasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


class MfaCodeBody(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class MfaDisableBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class ProvisionBody(RegisterBody):
    role: str = Field(default="trader", pattern="^(admin|trader|viewer)$")


class StatusBody(BaseModel):
    status: str = Field(pattern="^(active|disabled)$")
    reason: str | None = Field(default=None, max_length=255)


class RoleBody(BaseModel):
    role: str = Field(pattern="^(admin|trader|viewer)$")


# ------------------------------------------------------------------- utils
def _require_database_mode(settings: Any) -> None:
    if not database_auth_enabled(settings):
        raise HTTPException(status_code=503, detail="database_auth_not_enabled")


def _client(request: Request) -> tuple[str | None, str | None]:
    ip = request.client.host if request.client else None
    return ip, request.headers.get("user-agent")


def _error(exc: AuthError) -> HTTPException:
    headers = {}
    if exc.code == "account_locked" and "retry_after" in exc.detail:
        headers["Retry-After"] = str(exc.detail["retry_after"])
    return HTTPException(
        status_code=getattr(exc, "status_code", 400),
        detail={"code": getattr(exc, "code", "auth_error"), "message": str(exc)},
        headers=headers or None,
    )


def _set_session_cookies(
    response: Response, settings: Any, tokens: Any, refresh_days: int
) -> None:
    max_age = max(60, int(refresh_days) * 86400)
    common = {
        "path": COOKIE_PATH,
        "secure": bool(getattr(settings, "AUTH_COOKIE_SECURE", False)),
        "samesite": str(getattr(settings, "AUTH_COOKIE_SAMESITE", "lax")),
        "domain": getattr(settings, "AUTH_COOKIE_DOMAIN", None),
        "max_age": max_age,
    }
    response.set_cookie(
        REFRESH_COOKIE, tokens.refresh_token, httponly=True, **common
    )
    response.set_cookie(CSRF_COOKIE, tokens.csrf_token, httponly=False, **common)


def _auth_error_response(exc: AuthError, settings: Any, response: Response) -> JSONResponse:
    """Return an error response that also clears cookies (HTTPException can't)."""
    _clear_session_cookies(response, settings)
    error = _error(exc)
    payload = {"detail": error.detail}
    result = JSONResponse(status_code=error.status_code, content=payload)
    for header, value in (error.headers or {}).items():
        result.headers[header] = value
    getter = getattr(response.headers, "getlist", None) or getattr(
        response.headers, "get_list"
    )
    for cookie in getter("set-cookie"):
        result.headers.append("set-cookie", cookie)
    return result


def _clear_session_cookies(response: Response, settings: Any) -> None:
    common = {
        "path": COOKIE_PATH,
        "secure": bool(getattr(settings, "AUTH_COOKIE_SECURE", False)),
        "samesite": str(getattr(settings, "AUTH_COOKIE_SAMESITE", "lax")),
        "domain": getattr(settings, "AUTH_COOKIE_DOMAIN", None),
    }
    response.delete_cookie(REFRESH_COOKIE, **common)
    response.delete_cookie(CSRF_COOKIE, **common)


def _token_payload(settings: Any, tokens: Any) -> dict[str, Any]:
    return {
        "access_token": tokens.access_token,
        "token_type": "bearer",
        "expires_in": tokens.expires_in,
        "csrf_token": tokens.csrf_token,
        "session_id": tokens.session_id,
        "mfa_verified": tokens.mfa_verified,
    }


# ------------------------------------------------------------------ routes
@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterBody,
    request: Request,
    settings: Any = Depends(get_app_settings),
    service: Any = Depends(get_auth_service),
) -> dict[str, Any]:
    _require_database_mode(settings)
    ip, ua = _client(request)
    try:
        view = service.register_user(
            body.username, body.password, email=body.email, ip=ip, user_agent=ua
        )
    except AuthError as exc:
        raise _error(exc) from None
    return view.__dict__ if hasattr(view, "__dict__") else {"user_id": view.user_id}


@router.post("/login")
async def login(
    body: LoginBody,
    request: Request,
    response: Response,
    settings: Any = Depends(get_app_settings),
    service: Any = Depends(get_auth_service),
) -> dict[str, Any]:
    _require_database_mode(settings)
    ip, ua = _client(request)
    try:
        result = service.authenticate(body.username, body.password, ip=ip, user_agent=ua)
    except AuthError as exc:
        raise _error(exc) from None
    if result.mfa_required:
        return {"mfa_required": True, "mfa_token": result.mfa_token}
    _set_session_cookies(
        response, settings, result.tokens, int(getattr(settings, "AUTH_REFRESH_TOKEN_DAYS", 14))
    )
    return {"mfa_required": False, **_token_payload(settings, result.tokens)}


@router.post("/mfa/verify")
async def mfa_verify(
    body: MfaVerifyBody,
    request: Request,
    response: Response,
    settings: Any = Depends(get_app_settings),
    service: Any = Depends(get_auth_service),
) -> dict[str, Any]:
    _require_database_mode(settings)
    ip, ua = _client(request)
    try:
        tokens = service.verify_mfa_login(body.mfa_token, body.code, ip=ip, user_agent=ua)
    except AuthError as exc:
        raise _error(exc) from None
    _set_session_cookies(
        response, settings, tokens, int(getattr(settings, "AUTH_REFRESH_TOKEN_DAYS", 14))
    )
    return {"mfa_required": False, **_token_payload(settings, tokens)}


@router.post("/refresh")
async def refresh(
    request: Request,
    response: Response,
    settings: Any = Depends(get_app_settings),
    service: Any = Depends(get_auth_service),
) -> dict[str, Any]:
    _require_database_mode(settings)
    refresh_token = request.cookies.get(REFRESH_COOKIE) or ""
    csrf_cookie = request.cookies.get(CSRF_COOKIE)
    csrf_header = request.headers.get(CSRF_HEADER)
    ip, ua = _client(request)
    try:
        tokens = service.refresh(
            refresh_token,
            csrf_cookie=csrf_cookie,
            csrf_header=csrf_header,
            ip=ip,
            user_agent=ua,
        )
    except AuthError as exc:
        return _auth_error_response(exc, settings, response)
    _set_session_cookies(
        response, settings, tokens, int(getattr(settings, "AUTH_REFRESH_TOKEN_DAYS", 14))
    )
    return _token_payload(settings, tokens)


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    settings: Any = Depends(get_app_settings),
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_database_mode(settings)
    ip, _ua = _client(request)
    try:
        service.logout(principal, ip=ip)
    except AuthError as exc:
        raise _error(exc) from None
    _clear_session_cookies(response, settings)
    return {"status": "logged_out"}


@router.get("/me")
async def me(
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    return {
        "user_id": principal.user_id,
        "username": principal.username,
        "roles": list(principal.roles),
        "session_id": principal.session_id,
        "mfa_verified": bool(principal.mfa_verified),
    }


@router.get("/sessions")
async def list_sessions(
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> list[dict[str, Any]]:
    return [
        {
            "session_id": item.session_id,
            "created_at": item.created_at.isoformat(),
            "last_used_at": item.last_used_at.isoformat(),
            "expires_at": item.expires_at.isoformat(),
            "mfa_verified": item.mfa_verified,
            "current": item.current,
        }
        for item in service.list_sessions(principal)
    ]


@router.delete("/sessions/{session_id}")
async def revoke_session(
    session_id: str,
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        service.revoke_session(principal, session_id)
    except AuthError as exc:
        raise _error(exc) from None
    return {"status": "revoked", "session_id": session_id}


@router.post("/password/reset-request", status_code=status.HTTP_202_ACCEPTED)
async def password_reset_request(
    body: ResetRequestBody,
    request: Request,
    settings: Any = Depends(get_app_settings),
    service: Any = Depends(get_auth_service),
) -> dict[str, Any]:
    _require_database_mode(settings)
    ip, ua = _client(request)
    result = service.request_password_reset(body.username, ip=ip)
    payload: dict[str, Any] = {"accepted": True}
    if result.token and bool(getattr(settings, "AUTH_PASSWORD_RESET_RETURN_TOKEN", False)):
        payload["reset_token"] = result.token
    return payload


@router.post("/password/reset-confirm")
async def password_reset_confirm(
    body: ResetConfirmBody,
    request: Request,
    service: Any = Depends(get_auth_service),
) -> dict[str, Any]:
    ip, _ua = _client(request)
    try:
        service.confirm_password_reset(body.token, body.new_password, ip=ip)
    except AuthError as exc:
        raise _error(exc) from None
    return {"status": "password_reset"}


@router.post("/password/change")
async def password_change(
    body: ChangePasswordBody,
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        service.change_password(principal, body.current_password, body.new_password)
    except AuthError as exc:
        raise _error(exc) from None
    return {"status": "password_changed"}


@router.post("/mfa/enroll")
async def mfa_enroll(
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, str]:
    try:
        return service.enroll_mfa(principal)
    except AuthError as exc:
        raise _error(exc) from None


@router.post("/mfa/confirm")
async def mfa_confirm(
    body: MfaCodeBody,
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        service.confirm_mfa(principal, body.code)
    except AuthError as exc:
        raise _error(exc) from None
    return {"status": "mfa_enabled"}


@router.post("/mfa/disable")
async def mfa_disable(
    body: MfaDisableBody,
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        service.disable_mfa(principal, body.password)
    except AuthError as exc:
        raise _error(exc) from None
    return {"status": "mfa_disabled"}


# ------------------------------------------------------------------- admin
def _require_admin(principal: AuthenticatedUser) -> None:
    if "admin" not in set(principal.roles or ()):
        raise HTTPException(status_code=403, detail="Not enough permissions")


@router.get("/users")
async def admin_list_users(
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> list[dict[str, Any]]:
    _require_admin(principal)
    return [view.__dict__ for view in service.list_users()]


@router.post("/users", status_code=status.HTTP_201_CREATED)
async def admin_provision(
    body: ProvisionBody,
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_admin(principal)
    try:
        view = service.register_user(
            body.username, body.password, email=body.email, role=body.role, actor=principal
        )
    except AuthError as exc:
        raise _error(exc) from None
    return view.__dict__


@router.patch("/users/{user_id}/status")
async def admin_status(
    user_id: str,
    body: StatusBody,
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_admin(principal)
    try:
        view = service.update_user_status(
            user_id, body.status, actor=principal, reason=body.reason
        )
    except AuthError as exc:
        raise _error(exc) from None
    return view.__dict__


@router.patch("/users/{user_id}/role")
async def admin_role(
    user_id: str,
    body: RoleBody,
    service: Any = Depends(get_auth_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_admin(principal)
    try:
        view = service.update_user_role(user_id, body.role, actor=principal)
    except AuthError as exc:
        raise _error(exc) from None
    return view.__dict__
