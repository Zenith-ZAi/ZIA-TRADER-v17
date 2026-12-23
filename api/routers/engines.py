"""Engine lifecycle, runtime reload, and dashboard websocket routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect

from api.dependencies import (
    authenticate_websocket,
    get_admin_user,
    get_trader_user,
    get_trading_manager,
)
from api.runtime_services import runtime_status_payload, start_engine, stop_engines
from api.runtime_services import authoritative_operations_status

router = APIRouter()


def _decision_database(request: Request) -> Any:
    runtime = getattr(request.app.state, "runtime", None)
    db = getattr(runtime, "db_manager", None)
    if db is None:
        trading = getattr(runtime, "trading_manager", None)
        db = getattr(trading, "db_manager", None)
    if db is None or not callable(getattr(db, "list_decision_snapshots", None)):
        raise HTTPException(status_code=503, detail="Rastreabilidade persistida indisponível")
    return db


@router.get("/decisions")
def list_refined_decisions(
    request: Request,
    symbol: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=200),
    current_user: dict[str, Any] = Depends(get_trader_user),
) -> dict[str, Any]:
    """Read-only persisted evidence; never authorizes or submits an order."""
    records = _decision_database(request).list_decision_snapshots(symbol=symbol, limit=limit)
    return {"schema_version": "b17_2_decision_trace_v1", "records": records,
            "execution_authorized": False, "orders_sent": 0}


@router.get("/decisions/{snapshot_id}")
def get_refined_decision(
    snapshot_id: str,
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
) -> dict[str, Any]:
    if not snapshot_id or len(snapshot_id) > 128:
        raise HTTPException(status_code=422, detail="snapshot_id inválido")
    record = _decision_database(request).get_decision_snapshot(snapshot_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Decisão não encontrada")
    return {"schema_version": "b17_2_decision_trace_v1", "record": record,
            "execution_authorized": False, "orders_sent": 0}


async def _websocket_message(websocket: WebSocket, timeout: float) -> dict[str, Any]:
    """Read application frames, not the ASGI upgrade lifecycle event."""
    while True:
        message = await asyncio.wait_for(websocket.receive(), timeout=timeout)
        if message.get("type") == "websocket.connect":
            continue  # Starlette TestClient may replay upgrade to receive().
        if message.get("type") == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code", 1000))
        return message


@router.post("/runtime/reload")
async def reload_runtime(
    request: Request,
    current_user: dict[str, Any] = Depends(get_admin_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    profile = manager.reload_runtime_config()
    return {
        "reloaded": True,
        "profile": profile,
        "status": runtime_status_payload(request.app),
    }


@router.websocket("/ws/dashboard")
async def dashboard_websocket(websocket: WebSocket) -> None:
    accepted = False
    try:
        token = None
        if websocket.query_params.get("token"):
            # Reject leaked query credentials immediately, before any read.
            await authenticate_websocket(websocket)
        if not websocket.headers.get("authorization"):
            # B19.1: navegadores só enviam a primeira mensagem depois de receber o
            # 101 (RFC 6455 §4.1). Sem accept() prévio, servidor e navegador ficam
            # esperando um ao outro até o timeout. Aceita a conexão, mas nenhum
            # dado é enviado antes da autenticação; falha fecha com 1008.
            await websocket.accept()
            accepted = True
            first = await _websocket_message(websocket, 10)
            frame = first.get("text")
            if not frame or len(frame) > 4096:
                raise HTTPException(status_code=401, detail="Handshake autenticado obrigatório")
            try:
                import json
                auth = json.loads(frame)
                token = auth.get("access_token") if isinstance(auth, dict) and auth.get("type") == "auth" and auth.get("schema_version") == "b14_ws_auth_v1" else None
            except ValueError:
                token = None
            if not isinstance(token, str):
                raise HTTPException(status_code=401, detail="Handshake autenticado obrigatório")
        await authenticate_websocket(websocket, token=token)
        if getattr(websocket.app.state, "runtime", None) is None:
            raise HTTPException(status_code=503, detail="application_runtime_not_started")
    except (HTTPException, TimeoutError, KeyError, WebSocketDisconnect):
        await websocket.close(code=1008)
        return
    if not accepted:
        await websocket.accept()
    try:
        await websocket.send_json({"type": "snapshot", "schema_version": "b14_operations_ws_v1", "status": authoritative_operations_status(websocket.app)})
        while True:
            # Browsers have no control frames via WebSocket JS API: enforce idle.
            message = await _websocket_message(websocket, 30)
            if message.get("type") != "websocket.receive":
                continue
            try:
                # No subsequent message may replace the authenticated identity.
                await websocket.send_json({"type": "snapshot", "schema_version": "b14_operations_ws_v1", "status": authoritative_operations_status(websocket.app)})
            except HTTPException:
                await websocket.close(code=1011)
                return
    except TimeoutError:
        await websocket.close(code=1000)
    except WebSocketDisconnect:
        return


@router.post("/trading/start")
async def start_trading(
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    started = await start_engine(request.app, "trading", manager.start_trading)
    return {
        "message": "Motor de Trading iniciado." if started else "Motor de Trading já estava em execução.",
        "started": started,
    }


@router.post("/sniper/start")
async def start_sniper(
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, Any]:
    started = await start_engine(request.app, "sniper", manager.start_sniper)
    return {
        "message": "Motor Sniper iniciado." if started else "Motor Sniper já estava em execução.",
        "started": started,
    }


@router.post("/trading/stop")
async def stop_trading(
    request: Request,
    current_user: dict[str, Any] = Depends(get_trader_user),
    manager: Any = Depends(get_trading_manager),
) -> dict[str, str]:
    await stop_engines(request.app, manager)
    return {"message": "Todos os motores parados."}
