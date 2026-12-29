"""Authenticated operations and supervised order endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from api.dependencies import (
    get_admin_user,
    get_database_manager,
    get_trader_user,
    get_trading_manager,
)
from api.runtime_services import authoritative_operations_status, runtime_status_payload

router = APIRouter()


@router.get("/admin/dashboard")
async def admin_dashboard(
    request: Request,
    current_user: dict[str, Any] = Depends(get_admin_user),
) -> dict[str, Any]:
    return {
        "message": f"Welcome, admin {current_user['username']}",
        "status": runtime_status_payload(request.app),
    }


@router.post("/admin/kill-switch")
async def admin_kill_switch(
    reason: str = Body(..., embed=True, min_length=3, max_length=200),
    current_user: dict[str, Any] = Depends(get_admin_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    return await manager.trigger_kill_switch(reason, actor=current_user["username"])


@router.get("/status")
async def status_alias(
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
) -> dict[str, Any]:
    return authoritative_operations_status(request.app)


@router.post("/order")
async def create_order(
    order: dict[str, Any] = Body(...),
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    payload = dict(order)
    requested_source = str(payload.pop("source", "manual")).lower()
    # AI-originated orders are internal and cannot use this public endpoint.
    if requested_source != "manual":
        raise HTTPException(status_code=400, detail="source só pode ser manual nesta rota")
    payload.pop("confirmed", None)
    owner = str(current_user.get("user_id") or current_user.get("username") or "")
    if not owner:
        raise HTTPException(status_code=401, detail="identidade ausente")
    try:
        return await manager.order_manager.submit(
            payload,
            source="manual",
            confirmed=False,
            user_id=owner,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/order/confirm")
async def confirm_order(
    request: dict[str, Any] = Body(...),
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    token = str(request.get("confirmation_token", ""))
    approved = bool(request.get("approved", True))
    owner = str(current_user.get("user_id") or current_user.get("username") or "")
    if not owner:
        raise HTTPException(status_code=401, detail="identidade ausente")
    try:
        return await manager.order_manager.confirm(token, approved=approved, user_id=owner)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/logs")
async def logs_alias(
    current_user: dict[str, Any] = Depends(get_trader_user),
    db_manager: Any = Depends(get_database_manager),
) -> dict[str, Any]:
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
    logs = [
        item
        for item in db_manager.get_system_logs("default_account")
        if item.timestamp and item.timestamp >= cutoff
    ]
    return {
        "since": cutoff.isoformat(),
        "logs": [
            {
                "timestamp": item.timestamp.isoformat(),
                "level": item.level,
                "module": item.module,
                "message": item.message,
            }
            for item in logs
        ],
    }


@router.get("/dashboard/status")
async def dashboard_status(
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
) -> dict[str, Any]:
    return authoritative_operations_status(request.app)


@router.get("/system/status")
async def system_status(
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
) -> dict[str, Any]:
    return authoritative_operations_status(request.app)


@router.get("/models/preflight")
async def models_preflight(
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
) -> dict[str, Any]:
    status = authoritative_operations_status(request.app)
    return {"schema_version": "b14_model_preflight_status_v1", "models": status["models"], "model_status": status["model_status"], "execution_mode": "inference_only", "production_eligible": False}


@router.get("/ledger/status")
async def ledger_status(
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
    db_manager: Any = Depends(get_database_manager),
) -> dict[str, Any]:
    status = authoritative_operations_status(request.app)
    scopes_count = 0
    facts_count = 0
    closures_count = 0
    try:
        from sqlalchemy import func, select
        from database import LedgerFactV1, LedgerPeriodClosureV1, LedgerScopeV1

        with db_manager.get_session() as session:
            scopes_count = int(session.scalar(select(func.count()).select_from(LedgerScopeV1)) or 0)
            facts_count = int(session.scalar(select(func.count()).select_from(LedgerFactV1)) or 0)
            closures_count = int(session.scalar(select(func.count()).select_from(LedgerPeriodClosureV1)) or 0)
    except Exception:
        pass
    return {
        "schema_version": "b19_4_ledger_status_v1",
        "runtime_ledger": status.get("ledger", {}),
        "authoritative_ledger": {
            "schema_revision": "d8a11c4e52f0",
            "append_only": True,
            "scopes": scopes_count,
            "facts": facts_count,
            "period_closures": closures_count,
            "evidence_classes_isolated": True,
            "fail_closed_on_missing_evidence": True,
        },
        "account_scope": status.get("account_scope", {}),
        "production_eligible": False,
    }


@router.post("/order/cancel")
async def cancel_order(
    request: dict[str, Any] = Body(...),
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    if set(request) != {"order_id", "symbol"}:
        raise HTTPException(status_code=400, detail="campos_exatos: order_id, symbol")
    order_id, symbol = request.get("order_id"), request.get("symbol")
    if not isinstance(order_id, str) or not order_id or len(order_id) > 128 or not isinstance(symbol, str) or not symbol or len(symbol) > 32:
        raise HTTPException(status_code=400, detail="identificador_cancelamento_invalido")
    owner = str(current_user.get("user_id") or current_user.get("username") or "")
    if not owner:
        raise HTTPException(status_code=401, detail="identidade ausente")
    try:
        result = await manager.order_manager.cancel(order_id, symbol, user_id=owner)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if result.get("status") == "rejected":
        raise HTTPException(status_code=403, detail=result["reason"])
    if result.get("status") == "error":
        raise HTTPException(status_code=409, detail=result["reason"])
    return result
