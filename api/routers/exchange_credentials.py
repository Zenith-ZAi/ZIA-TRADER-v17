"""B4 exchange credential routes (owner-scoped, backend is the authority).

Secrets are accepted only in request bodies over the API, written to the
KMS-backed vault and never returned. Responses contain metadata only.
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from api.dependencies import (
    get_app_settings,
    get_connection_manager,
    get_credential_service,
    get_current_principal,
    database_auth_enabled,
)
from security.exchange_connection_manager import (
    ExchangeConnectionError,
    LiveConnectionRefused,
)
from security.identity import AuthError, AuthenticatedUser

router = APIRouter(prefix="/exchange-credentials", tags=["exchange-credentials"])

SECRET_MIN = 8
SECRET_MAX = 512


class CreateBody(BaseModel):
    exchange: str = Field(min_length=2, max_length=32)
    environment: str = Field(pattern="^(testnet|demo|live)$")
    account_label: str = Field(min_length=2, max_length=64)
    api_key: str = Field(min_length=SECRET_MIN, max_length=SECRET_MAX)
    api_secret: str = Field(min_length=SECRET_MIN, max_length=SECRET_MAX)


class UpdateSecretBody(BaseModel):
    expected_version: int = Field(ge=1)
    api_key: str = Field(min_length=SECRET_MIN, max_length=SECRET_MAX)
    api_secret: str = Field(min_length=SECRET_MIN, max_length=SECRET_MAX)


class UpdateLabelBody(BaseModel):
    expected_version: int = Field(ge=1)
    account_label: str = Field(min_length=2, max_length=64)


def _require_database_mode(settings: Any) -> None:
    if not database_auth_enabled(settings):
        raise HTTPException(status_code=503, detail="database_auth_not_enabled")


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, AuthError):
        return HTTPException(
            status_code=getattr(exc, "status_code", 400),
            detail={"code": getattr(exc, "code", "error"), "message": str(exc)},
        )
    if isinstance(exc, LiveConnectionRefused):
        return HTTPException(status_code=403, detail={"code": "live_blocked", "message": str(exc)})
    if isinstance(exc, ExchangeConnectionError):
        return HTTPException(
            status_code=400, detail={"code": "connection_error", "message": str(exc)}
        )
    return HTTPException(status_code=500, detail={"code": "internal_error"})


def _check_target(principal: AuthenticatedUser, target_user_id: str | None) -> str:
    if target_user_id and target_user_id != principal.user_id:
        if "admin" not in set(principal.roles or ()):
            raise HTTPException(status_code=404, detail="credencial não encontrada")
        return target_user_id
    return principal.user_id


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_credential(
    body: CreateBody,
    settings: Any = Depends(get_app_settings),
    service: Any = Depends(get_credential_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
    target_user_id: str | None = Query(default=None),
) -> dict[str, Any]:
    _require_database_mode(settings)
    owner = _check_target(principal, target_user_id)
    try:
        view = service.create(
            principal,
            exchange=body.exchange,
            environment=body.environment,
            account_label=body.account_label,
            api_key=body.api_key,
            api_secret=body.api_secret,
            target_user_id=owner,
        )
    except Exception as exc:  # noqa: BLE001 - mapeado sem vazar segredo
        raise _error(exc) from None
    return asdict(view)


@router.get("")
async def list_credentials(
    settings: Any = Depends(get_app_settings),
    service: Any = Depends(get_credential_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
    target_user_id: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    _require_database_mode(settings)
    owner = _check_target(principal, target_user_id)
    return [asdict(view) for view in service.list_for_user(principal, target_user_id=owner)]


@router.get("/{credential_id}")
async def get_credential(
    credential_id: str,
    service: Any = Depends(get_credential_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        return asdict(service.get(principal, credential_id))
    except AuthError as exc:
        raise _error(exc) from None


@router.put("/{credential_id}/secret")
async def update_secret(
    credential_id: str,
    body: UpdateSecretBody,
    service: Any = Depends(get_credential_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        view = service.update_secret(
            principal,
            credential_id,
            expected_version=body.expected_version,
            api_key=body.api_key,
            api_secret=body.api_secret,
        )
    except Exception as exc:  # noqa: BLE001
        raise _error(exc) from None
    return asdict(view)


@router.patch("/{credential_id}")
async def update_label(
    credential_id: str,
    body: UpdateLabelBody,
    service: Any = Depends(get_credential_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        view = service.update_label(
            principal,
            credential_id,
            expected_version=body.expected_version,
            account_label=body.account_label,
        )
    except AuthError as exc:
        raise _error(exc) from None
    return asdict(view)


@router.delete("/{credential_id}")
async def revoke_credential(
    credential_id: str,
    service: Any = Depends(get_credential_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        view = service.revoke(principal, credential_id)
    except Exception as exc:  # noqa: BLE001
        raise _error(exc) from None
    return asdict(view)


@router.post("/{credential_id}/validate")
async def validate_credential(
    credential_id: str,
    service: Any = Depends(get_credential_service),
    manager: Any = Depends(get_connection_manager),
    principal: AuthenticatedUser = Depends(get_current_principal),
    target_user_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """Signed read-only validation against the credential environment."""
    owner = _check_target(principal, target_user_id)
    try:
        view = service.get(principal, credential_id, target_user_id=owner)
        resolved = service.resolve_for_execution(
            owner, credential_id, environment=view.environment, for_validation=True
        )
    except AuthError as exc:
        raise _error(exc) from None
    try:
        result = manager.validate(
            exchange=view.exchange,
            environment=view.environment,
            credentials=resolved.credentials,
        )
    except (ExchangeConnectionError, LiveConnectionRefused) as exc:
        raise _error(exc) from None
    try:
        updated = service.mark_validated(
            owner,
            credential_id,
            passed=result.passed,
            account_identity=result.account_identity,
            permissions=result.permissions,
            error_code=result.error_code
            if not result.passed or result.status == "permissions_unverified"
            else None,
            expected_version=view.version,
        )
    except AuthError as exc:
        raise _error(exc) from None
    return {
        "credential": asdict(updated),
        "validation": {
            "passed": result.passed,
            "status": result.status,
            "http_status": result.http_status,
            "latency_ms": result.latency_ms,
            "error_code": result.error_code,
        },
    }
