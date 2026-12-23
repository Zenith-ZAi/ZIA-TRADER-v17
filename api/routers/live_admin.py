"""B4 admin routes: per-user live authorization and emergency disable."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.dependencies import (
    get_credential_service,
    get_current_principal,
    get_live_arm_store,
    get_live_gate,
)
from execution.live_gate import LiveGateBlocked, LiveGateForbidden
from database import utc_now
from security.live_arm_store import LiveArmError
from security.identity import AuthError, AuthenticatedUser, NotFound

router = APIRouter(prefix="/admin/live", tags=["admin-live"])


class RequestBody(BaseModel):
    reason: str | None = Field(default=None, max_length=255)


class ApproveBody(BaseModel):
    expires_in_days: int = Field(default=30, ge=1, le=365)
    reason: str | None = Field(default=None, max_length=255)


class EmergencyBody(BaseModel):
    disabled: bool
    user_id: str | None = None
    reason: str | None = Field(default=None, max_length=255)


class ArmBody(BaseModel):
    credential_id: str = Field(min_length=1, max_length=64)
    ttl_seconds: int = Field(default=3600, ge=1, le=86400)
    reason: str | None = Field(default=None, max_length=255)


def _require_admin(principal: AuthenticatedUser) -> None:
    if "admin" not in set(principal.roles or ()):
        raise HTTPException(status_code=403, detail="Not enough permissions")


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, LiveArmError):
        return HTTPException(
            status_code=getattr(exc, "status_code", 403),
            detail={"code": getattr(exc, "code", "live_arm_error"), "message": str(exc)},
        )
    if isinstance(exc, LiveGateForbidden):
        return HTTPException(status_code=403, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, NotFound):
        return HTTPException(status_code=404, detail={"code": "not_found", "message": str(exc)})
    if isinstance(exc, AuthError):
        return HTTPException(
            status_code=getattr(exc, "status_code", 400),
            detail={"code": getattr(exc, "code", "error"), "message": str(exc)},
        )
    return HTTPException(status_code=500, detail={"code": "internal_error"})


@router.get("/decision")
async def my_decision(
    gate: Any = Depends(get_live_gate),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    return gate.evaluate(principal.user_id, environment="live").as_dict()


@router.get("/me")
async def my_authorization(
    gate: Any = Depends(get_live_gate),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    view = gate.get_authorization(principal)
    return {
        "authorization": view.as_dict() if view is not None else None,
        "decision": gate.evaluate(principal.user_id, environment="live").as_dict(),
    }


@router.post("/request")
async def request_authorization(
    body: RequestBody,
    gate: Any = Depends(get_live_gate),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        view = gate.request_authorization(principal, reason=body.reason)
    except AuthError as exc:
        raise _error(exc) from None
    return view.as_dict()


@router.get("/emergency/status")
async def emergency_status(
    gate: Any = Depends(get_live_gate),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_admin(principal)
    return gate.emergency_status()


@router.post("/emergency")
async def set_emergency(
    body: EmergencyBody,
    gate: Any = Depends(get_live_gate),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_admin(principal)
    try:
        return gate.set_emergency_disable(
            principal, disabled=body.disabled, user_id=body.user_id, reason=body.reason
        )
    except LiveGateForbidden as exc:
        raise _error(exc) from None


@router.get("/arm")
async def my_arm(
    store: Any = Depends(get_live_arm_store),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    view = store.status(principal.user_id)
    armed = bool(
        view is not None
        and view.revoked_at is None
        and view.expires_at is not None
        and view.expires_at > utc_now()
    )
    return {"armed": armed, "arm": view.as_dict() if view is not None else None}


@router.post("/arm")
async def arm_live(
    body: ArmBody,
    gate: Any = Depends(get_live_gate),
    store: Any = Depends(get_live_arm_store),
    credentials: Any = Depends(get_credential_service),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    try:
        credential = credentials.get(principal, body.credential_id)
    except AuthError as exc:
        raise _error(exc) from None
    if str(credential.environment) != "live" or str(credential.status) != "active":
        raise HTTPException(
            status_code=403,
            detail={"code": "live_arm_credential_invalid", "message": "credencial live ativa é obrigatória"},
        )
    decision = gate.evaluate(principal.user_id, environment="live")
    if not decision.allowed:
        raise HTTPException(
            status_code=403,
            detail={"code": "live_blocked", "reasons": list(decision.reasons)},
        )
    try:
        view = store.arm(
            principal.user_id,
            body.credential_id,
            armed_by=principal.user_id,
            ttl_seconds=body.ttl_seconds,
            reason=body.reason,
        )
    except LiveArmError as exc:
        raise _error(exc) from None
    return view.as_dict()


@router.delete("/arm")
async def disarm_live(
    store: Any = Depends(get_live_arm_store),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    if not store.disarm(principal.user_id, actor=principal.user_id):
        raise HTTPException(status_code=404, detail="armadura live inexistente")
    return {"armed": False}


@router.get("/{user_id}")
async def get_authorization(
    user_id: str,
    gate: Any = Depends(get_live_gate),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_admin(principal)
    view = gate.get_authorization(
        AuthenticatedUser(user_id=user_id, username=user_id, roles=[])
    )
    return {
        "authorization": view.as_dict() if view is not None else None,
        "decision": gate.evaluate(user_id, environment="live").as_dict(),
    }


@router.post("/{user_id}/approve")
async def approve(
    user_id: str,
    body: ApproveBody,
    gate: Any = Depends(get_live_gate),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_admin(principal)
    try:
        view = gate.approve(
            principal, user_id, expires_in_days=body.expires_in_days, reason=body.reason
        )
    except Exception as exc:  # noqa: BLE001
        raise _error(exc) from None
    return view.as_dict()


@router.post("/{user_id}/revoke")
async def revoke(
    user_id: str,
    gate: Any = Depends(get_live_gate),
    principal: AuthenticatedUser = Depends(get_current_principal),
) -> dict[str, Any]:
    _require_admin(principal)
    try:
        view = gate.revoke(principal, user_id)
    except Exception as exc:  # noqa: BLE001
        raise _error(exc) from None
    return view.as_dict()
