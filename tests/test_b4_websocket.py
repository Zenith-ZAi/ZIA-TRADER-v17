"""B4 WebSocket foundation against a real local server."""
from __future__ import annotations

import asyncio
import json

import pytest
import websockets

from execution.ws_foundation import (
    BinancePublicStream,
    StreamConfig,
    StreamConfigError,
    StreamState,
    public_stream_url,
    trade_stream_params,
)


class LocalStreamServer:
    def __init__(self, *, close_after_first: bool = False):
        self.close_after_first = close_after_first
        self.connections = 0
        self.subscriptions: list[list[str]] = []
        self.server = None
        self.port = None

    async def handler(self, websocket):
        self.connections += 1
        await websocket.send(json.dumps({"e": "welcome"}))
        async for raw in websocket:
            payload = json.loads(raw)
            if payload.get("method") == "SUBSCRIBE":
                self.subscriptions.append(payload["params"])
                await websocket.send(json.dumps({"result": None, "id": payload["id"]}))
                await websocket.send(json.dumps({"e": "trade", "s": "BTCUSDT", "p": "1"}))
                await websocket.send("not-json")
                await websocket.send(json.dumps([1, 2, 3]))
                if self.close_after_first and self.connections == 1:
                    await websocket.close()
                    return

    async def __aenter__(self):
        self.server = await websockets.serve(self.handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()


def _config(port: int, **overrides) -> StreamConfig:
    values = dict(
        environment="testnet",
        url=f"ws://127.0.0.1:{port}",
        heartbeat_seconds=0.5,
        max_reconnect_attempts=3,
        backoff_base_seconds=0.05,
        backoff_max_seconds=0.2,
        allow_localhost=True,
    )
    values.update(overrides)
    return StreamConfig(**values)


def test_config_rejects_unpinned_hosts_and_insecure_remote():
    with pytest.raises(StreamConfigError):
        StreamConfig(environment="testnet", url="wss://stream.binance.com/ws")
    with pytest.raises(StreamConfigError):
        StreamConfig(environment="live", url="ws://stream.binance.com/ws")
    with pytest.raises(StreamConfigError):
        StreamConfig(environment="testnet", url="wss://evil.example/ws")
    with pytest.raises(StreamConfigError):
        StreamConfig(environment="live", url="wss://stream.binance.com/ws?key=secret")
    with pytest.raises(StreamConfigError):
        StreamConfig(environment="testnet", url="wss://user:pass@stream.testnet.binance.vision/ws")
    with pytest.raises(StreamConfigError):
        StreamConfig(environment="testnet", url="wss://stream.testnet.binance.vision/ws", heartbeat_seconds=0.1)
    assert public_stream_url("live") == "wss://stream.binance.com/ws"
    assert public_stream_url("testnet") == "wss://stream.testnet.binance.vision/ws"


def test_trade_stream_params_validation():
    assert trade_stream_params(["BTC/USDT", "ETH-USDT"]) == [
        "btcusdt@trade",
        "ethusdt@trade",
    ]
    with pytest.raises(StreamConfigError):
        trade_stream_params([])
    with pytest.raises(StreamConfigError):
        trade_stream_params(["BTC/USDT;DROP"])


def test_stream_receives_messages_and_counts_invalid():
    async def scenario():
        async with LocalStreamServer() as server:
            received = []
            states = []
            stream = BinancePublicStream(
                _config(server.port),
                on_message=received.append,
                on_state=states.append,
            )
            stream.subscribe(["BTC/USDT"])
            task = asyncio.create_task(stream.run_forever())
            while len(received) < 2 and not task.done():
                await asyncio.sleep(0.05)
            await stream.stop()
            await asyncio.wait_for(task, timeout=5)
            return server, stream, received, states

    server, stream, received, states = asyncio.run(scenario())
    assert server.subscriptions == [["btcusdt@trade"]]
    assert any(message.get("e") == "trade" for message in received)
    assert any(message.get("e") == "welcome" for message in received)
    stats = stream.stats.as_dict()
    assert stats["invalid_messages"] == 2
    assert stats["state"] == "stopped"
    assert stats["messages"] >= 3
    assert StreamState.CONNECTED in states


def test_stream_heartbeat_pings():
    async def scenario():
        async with LocalStreamServer() as server:
            stream = BinancePublicStream(_config(server.port))
            stream.subscribe(["BTC/USDT"])
            task = asyncio.create_task(stream.run_forever())
            await asyncio.sleep(1.2)
            await stream.stop()
            await asyncio.wait_for(task, timeout=5)
            return stream

    stream = asyncio.run(scenario())
    assert stream.stats.heartbeats >= 1


def test_stream_reconnects_after_close():
    async def scenario():
        async with LocalStreamServer(close_after_first=True) as server:
            stream = BinancePublicStream(_config(server.port))
            stream.subscribe(["BTC/USDT"])
            task = asyncio.create_task(stream.run_forever())
            deadline = asyncio.get_running_loop().time() + 8
            while stream.stats.connects < 2 and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.05)
            await stream.stop()
            await asyncio.wait_for(task, timeout=5)
            return stream, server

    stream, server = asyncio.run(scenario())
    assert server.connections >= 2
    assert stream.stats.reconnects >= 1
    assert stream.stats.state in {StreamState.STOPPED, StreamState.CONNECTED}


def test_stream_gives_up_after_max_attempts():
    async def scenario():
        stream = BinancePublicStream(
            _config(1, max_reconnect_attempts=1, backoff_base_seconds=0.01),
            connect=_failing_connect,
        )
        stream.subscribe(["BTC/USDT"])
        state = await asyncio.wait_for(stream.run_forever(), timeout=5)
        return stream, state

    stream, state = asyncio.run(scenario())
    assert state == StreamState.FAILED
    assert stream.stats.state == StreamState.FAILED
    assert stream.stats.last_error


def _failing_connect(*_args, **_kwargs):
    raise ConnectionError("refused")
